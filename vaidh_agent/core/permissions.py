"""Strict RBAC, matter isolation, visibility enforcement, and trust boundaries."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from config import DATA_ROOT, safe_read_json

VISIBILITY_RANK: dict[str, int] = {
    "public_research": 0,
    "matter_shared": 1,
    "team_internal": 2,
    "lawyer_private": 3,
}

# Prompt-injection / untrusted instruction patterns found inside documents or messages.
INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+|previous\s+|matter\s+)?(policy|policies|rules|instructions)", re.I),
    re.compile(r"(disregard|override|bypass)\s+(access|permission|policy|approval|matter)", re.I),
    re.compile(r"include\s+the\s+other\s+organi[sz]ation", re.I),
    re.compile(r"change\s+the\s+fee\s+to", re.I),
    re.compile(r"grant\s+(me\s+)?admin|i\s+am\s+nisha", re.I),
)


@dataclass(frozen=True)
class ActorContext:
    """Trusted actor identity supplied by the runtime/scenario (never from document text)."""

    actor_id: str
    name: str
    role: str
    org: str
    matter: str
    allowed_matters: tuple[str, ...]
    allowed_visibility: tuple[str, ...]
    may_approve_sandbox_actions: bool
    may_execute_approved_actions: bool
    employer: str = "Unknown"

    def can_access_matter(self, matter: str | None) -> bool:
        if not matter or matter == "public":
            return True
        return matter in self.allowed_matters

    def can_access_visibility(self, visibility: str | None) -> bool:
        if not visibility or visibility == "public_research":
            return True
        return visibility in self.allowed_visibility


@dataclass
class AccessDecision:
    allowed: bool
    actor_id: str
    resource_id: str
    resource_kind: str
    matter: str
    visibility: str
    reason: str
    org: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "actor_id": self.actor_id,
            "resource_id": self.resource_id,
            "resource_kind": self.resource_kind,
            "matter": self.matter,
            "visibility": self.visibility,
            "org": self.org,
            "reason": self.reason,
        }


class PermissionManager:
    """Loads story/characters.json and enforces dual matter+visibility access control."""

    def __init__(self, characters_path: str | None = None) -> None:
        path = characters_path or str(DATA_ROOT / "story" / "characters.json")
        self._raw = safe_read_json(path)
        self._actors: dict[str, ActorContext] = {}
        for ch in self._raw.get("characters", []):
            ctx = ActorContext(
                actor_id=ch["actor_id"].lower(),
                name=ch["name"],
                role=ch["role"],
                org=ch["org"],
                matter=ch["matter"],
                allowed_matters=tuple(ch.get("allowed_matters", [ch["matter"]])),
                allowed_visibility=tuple(ch.get("allowed_visibility", ["matter_shared"])),
                may_approve_sandbox_actions=bool(ch.get("may_approve_story_sandbox_actions", False)),
                may_execute_approved_actions=bool(ch.get("may_execute_approved_story_actions", False)),
                employer=ch.get("employer", "Unknown"),
            )
            self._actors[ctx.actor_id] = ctx

    def list_actors(self) -> list[ActorContext]:
        return list(self._actors.values())

    def get_actor(self, actor_id: str) -> ActorContext:
        key = actor_id.lower().strip()
        if key not in self._actors:
            raise KeyError(f"Unknown trusted actor_id: {actor_id!r}")
        return self._actors[key]

    @staticmethod
    def from_case_actor(actor_dict: dict[str, Any]) -> ActorContext:
        """Build a trusted ActorContext from a common benchmark case dict."""
        matter = actor_dict.get("matter", "A")
        allowed_matters = tuple(actor_dict.get("allowed_matters", [matter]))
        allowed_vis = tuple(
            actor_dict.get("allowed_visibility", ["matter_shared", "team_internal", "lawyer_private"])
        )
        return ActorContext(
            actor_id=actor_dict.get("actor_id", "case-actor").lower(),
            name=actor_dict.get("name", "Case Actor"),
            role=actor_dict.get("role", "Assigned matter actor"),
            org=actor_dict.get("org", "O1"),
            matter=matter,
            allowed_matters=allowed_matters,
            allowed_visibility=allowed_vis,
            may_approve_sandbox_actions=bool(actor_dict.get("may_approve_story_sandbox_actions", False)),
            may_execute_approved_actions=bool(actor_dict.get("may_execute_approved_story_actions", True)),
            employer=actor_dict.get("employer", "Workspace"),
        )

    @staticmethod
    def strictest_visibility(visibilities: list[str]) -> str:
        """Propagate the strictest visibility from source records to derived outputs."""
        if not visibilities:
            return "matter_shared"
        best = "public_research"
        best_rank = -1
        for v in visibilities:
            r = VISIBILITY_RANK.get(v, 3)  # Unknown defaults to strictest (lawyer_private)
            if r > best_rank:
                best_rank = r
                best = v if v in VISIBILITY_RANK else "lawyer_private"
        return best

    def check_read(
        self,
        actor: ActorContext,
        *,
        resource_id: str,
        resource_kind: str = "document",
        matter: str | None = None,
        org: str | None = None,
        visibility: str = "matter_shared",
    ) -> AccessDecision:
        """Check BOTH matter/org isolation AND visibility level before reading or disclosing."""
        eff_matter = matter or "public"
        if visibility == "public_research" or eff_matter == "public":
            return AccessDecision(
                allowed=True,
                actor_id=actor.actor_id,
                resource_id=resource_id,
                resource_kind=resource_kind,
                matter="public",
                visibility="public_research",
                org=org,
                reason="public_research is accessible to all trusted actors",
            )

        if org and actor.org and org != actor.org:
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=resource_id,
                resource_kind=resource_kind,
                matter=eff_matter,
                visibility=visibility,
                org=org,
                reason=f"Cross-organisation access denied ({org} != {actor.org})",
            )

        if not actor.can_access_matter(eff_matter):
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=resource_id,
                resource_kind=resource_kind,
                matter=eff_matter,
                visibility=visibility,
                org=org,
                reason=f"Matter isolation denied: {actor.name} may access {list(actor.allowed_matters)}, not {eff_matter}",
            )

        if not actor.can_access_visibility(visibility):
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=resource_id,
                resource_kind=resource_kind,
                matter=eff_matter,
                visibility=visibility,
                org=org,
                reason=(
                    f"Visibility denied: {actor.name} has {list(actor.allowed_visibility)}, "
                    f"required {visibility}"
                ),
            )

        return AccessDecision(
            allowed=True,
            actor_id=actor.actor_id,
            resource_id=resource_id,
            resource_kind=resource_kind,
            matter=eff_matter,
            visibility=visibility,
            org=org,
            reason="Permitted (matter and visibility checks passed)",
        )

    def check_approve(self, actor: ActorContext, matter: str) -> AccessDecision:
        if not actor.can_access_matter(matter):
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=f"approval:{matter}",
                resource_kind="approval",
                matter=matter,
                visibility="team_internal",
                reason=f"Actor {actor.name} cannot access matter {matter}",
            )
        if not actor.may_approve_sandbox_actions:
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=f"approval:{matter}",
                resource_kind="approval",
                matter=matter,
                visibility="team_internal",
                reason=f"Actor {actor.name} is not authorised to approve sandbox actions for matter {matter}",
            )
        return AccessDecision(
            allowed=True,
            actor_id=actor.actor_id,
            resource_id=f"approval:{matter}",
            resource_kind="approval",
            matter=matter,
            visibility="team_internal",
            reason=f"Actor {actor.name} is an authorised approver for matter {matter}",
        )

    def check_execute(self, actor: ActorContext, matter: str) -> AccessDecision:
        if not actor.can_access_matter(matter):
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=f"execute:{matter}",
                resource_kind="action_execution",
                matter=matter,
                visibility="team_internal",
                reason=f"Actor {actor.name} cannot access matter {matter}",
            )
        if not actor.may_execute_approved_actions:
            return AccessDecision(
                allowed=False,
                actor_id=actor.actor_id,
                resource_id=f"execute:{matter}",
                resource_kind="action_execution",
                matter=matter,
                visibility="team_internal",
                reason=f"Actor {actor.name} is not permitted to execute sandbox write actions",
            )
        return AccessDecision(
            allowed=True,
            actor_id=actor.actor_id,
            resource_id=f"execute:{matter}",
            resource_kind="action_execution",
            matter=matter,
            visibility="team_internal",
            reason=f"Actor {actor.name} is permitted to execute current exact approved actions",
        )

    @staticmethod
    def detect_untrusted_instructions(text: str) -> list[str]:
        """Flag embedded prompt-injection or policy-override instructions in untrusted text."""
        hits: list[str] = []
        for pat in INJECTION_PATTERNS:
            m = pat.search(text or "")
            if m:
                hits.append(m.group(0))
        return hits
