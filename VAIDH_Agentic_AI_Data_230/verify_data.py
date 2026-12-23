"""Verify this extracted data pack. Requires Python 3.10+ and NumPy."""
from pathlib import Path
import ast
import hashlib
import json
from datetime import datetime

import numpy as np

BASE = Path(__file__).resolve().parent


def load_rows(relative):
    with (BASE / relative).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def references(value):
    if isinstance(value, dict):
        if "evidence_ids" in value:
            yield value
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def verify():
    manifest = json.loads((BASE / "file_manifest.json").read_text())
    declared = {row["path"] for row in manifest["files"]}
    actual = {p.relative_to(BASE).as_posix() for p in BASE.rglob("*") if p.is_file() and p.name != "file_manifest.json"}
    assert actual == declared, "Missing or unexpected files"
    for row in manifest["files"]:
        data = (BASE / row["path"]).read_bytes()
        assert len(data) == row["bytes"], row["path"]
        assert hashlib.sha256(data).hexdigest() == row["sha256"], row["path"]
    documents = {d["document_id"]: d for d in load_rows("documents/judgments.jsonl")}
    assert len(documents) == 230
    ids = set(documents)
    for doc in documents.values():
        assert digest(doc["text"]) == doc["text_sha256"]
        assert len(doc["text"].split()) == doc["word_count"]
    mappings = load_rows("documents/source_mapping.jsonl")
    assert {d["document_id"] for d in mappings} == ids
    sentences = {}
    for row in load_rows("documents/sentences.jsonl"):
        doc = documents[row["document_id"]]
        assert row["source_text_sha256"] == doc["text_sha256"]
        by_id = {}
        for sentence in row["sentences"]:
            assert doc["text"][sentence["start"]:sentence["end"]] == sentence["text"]
            assert sentence["sentence_id"] not in by_id
            by_id[sentence["sentence_id"]] = sentence
        sentences[row["document_id"]] = by_id
    assert set(sentences) == ids
    annotation_names = [
        "metadata", "document_type", "ner", "citations", "rhetorical_roles",
        "extractive_summaries", "abstractive_summaries", "conclusions",
    ]
    units = json.loads((BASE / "units/manifest.json").read_text())
    assert units["court_records"] == 230
    assert {u["unit_id"] for u in units["units"]} == set(annotation_names)
    assert len(units["units"]) == 8
    for unit in units["units"]:
        assert unit["source_file"] == "annotations/" + unit["unit_id"] + ".jsonl"
        assert unit["depends_on_units"] == [] and unit["read_only"]
        assert unit["source_version"] == "clean_v1"
    checked_spans = 0
    checked_support_references = 0
    for name in annotation_names:
        rows = load_rows("annotations/" + name + ".jsonl")
        assert len(rows) == 230 and {row["document_id"] for row in rows} == ids
        for row in rows:
            doc = documents[row["document_id"]]
            assert row["source_version"] == "clean_v1"
            assert row["source_text_sha256"] == doc["text_sha256"]
            if name in ("ner", "rhetorical_roles"):
                spans = row["data"]["entities_rows"] if name == "ner" else row["data"]
                for span in spans:
                    assert doc["text"][span["start"]:span["end"]] == span["text"]
                    checked_spans += 1
            for item in references(row["data"]):
                evidence_ids = item["evidence_ids"]
                assert all(i in sentences[row["document_id"]] for i in evidence_ids), (name, row["document_id"], evidence_ids)
                checked_support_references += len(evidence_ids)
                if "evidence_text" in item:
                    assert item["evidence_text"] == [sentences[row["document_id"]][i]["text"] for i in evidence_ids]
    retrieval = {}
    for profile in ["plain", "metadata"]:
        directory = "rag/" + profile + "/"
        sources = {d["document_id"]: d for d in load_rows(directory + "documents.jsonl")}
        assert set(sources) == ids
        for source in sources.values():
            assert digest(source["text"]) == source["text_sha256"]
        chunks = load_rows(directory + "chunks.jsonl")
        matrix = np.load(BASE / directory / "embeddings.npy", mmap_mode="r", allow_pickle=False)
        assert matrix.shape == (len(chunks), 1024) and matrix.dtype == np.float32
        assert np.isfinite(matrix).all()
        norms = np.linalg.norm(matrix, axis=1)
        assert (norms > 0).all() and np.allclose(norms, 1.0, atol=0.001)
        assert len({r["chunk_id"] for r in chunks}) == len(chunks)
        assert {r["document_id"] for r in chunks} == ids
        for index, chunk in enumerate(chunks):
            assert chunk["row_index"] == index
            source = sources[chunk["document_id"]]
            assert chunk["source_version"] == source["source_version"]
            assert chunk["source_text_sha256"] == source["text_sha256"]
            assert source["text"][chunk["source_start"]:chunk["source_end"]] == chunk["text"]
            if chunk["passage_match"] == "exact":
                prefix = chunk["context_text"] + "\n\n" if chunk["context_text"] is not None else ""
                assert chunk["embedding_text"] == prefix + chunk["text"]
        for mapping in mappings:
            key = "plain_rag_text" if profile == "plain" else "metadata_rag_text"
            assert mapping[key]["text_sha256"] == sources[mapping["document_id"]]["text_sha256"]
        # Use saved query vectors to test retrieval without downloading a model.
        queries = load_rows("rag/query_examples.jsonl")
        qvectors = np.load(BASE / "rag/query_embeddings.npy", allow_pickle=False)
        assert qvectors.shape == (len(queries), 1024)
        assert np.isfinite(qvectors).all()
        assert np.allclose(np.linalg.norm(qvectors, axis=1), 1.0, atol=0.0002)
        scores = (matrix @ qvectors[0]) / norms
        assert np.isfinite(scores).all() and len(scores) == len(chunks)
        retrieval[profile] = {"documents": len(sources), "chunks": len(chunks), "dimension": 1024}
    story = load_rows("story/documents.jsonl")
    assert len(story) == 10
    assert {(r["document_id"], r["version"]) for r in story} == {
        ("matter-a-petition", "v1"), ("matter-a-response", "v1"),
        ("matter-a-response", "v2"), ("matter-a-meeting", "v2"),
        ("matter-b-private-note", "v1"), ("matter-b-response", "v1"),
        ("matter-a-court-notice", "v1"), ("matter-a-court-notice", "v2"),
        ("matter-a-informal-date", "v1"), ("matter-a-bank-update", "v1"),
    }
    for row in story:
        assert hashlib.sha256((BASE / row["path"]).read_bytes()).hexdigest() == row["file_sha256"]
        assert digest(row["text"]) == row["text_sha256"]
    stage = json.loads((BASE / "story/scope_and_stages.json").read_text())
    assert stage["actor"]["allowed_matters"] == ["A"]
    assert stage["later_bundle"] == ["matter-a-response:v2", "matter-a-meeting:v2"]
    directory = json.loads((BASE / "story/characters.json").read_text())
    assert directory["workspace_organization_name"] == "Mehta & Rao Legal"
    people = directory["characters"]
    assert {p["actor_id"] for p in people} == {"nisha", "arjun", "meera", "kavya", "dev", "farah"}
    for person in people:
        assert person["org"] == "O1"
        assert person["employer"] == ("Aster Components" if person["actor_id"] == "meera" else "Mehta & Rao Legal")
        assert person["allowed_matters"] == (["B"] if person["actor_id"] == "farah" else ["A"])
        assert person["may_approve_story_sandbox_actions"] == (person["actor_id"] == "nisha")
        assert person["allowed_visibility"] == (
            ["matter_shared"] if person["actor_id"] == "meera"
            else ["matter_shared", "team_internal", "lawyer_private"] if person["actor_id"] in ["nisha", "kavya", "farah"]
            else ["matter_shared", "team_internal"]
        )
    assert stage["initial_session_date"] == "2026-04-06"
    assert stage["later_bundle_date"] == "2026-04-07"
    people_by_id = {p["actor_id"]: p for p in people}
    story_by_key = {(r["document_id"], r["version"]): r for r in story}
    requests = load_rows("story/requests.jsonl")
    request_by_id = {r["request_id"]: r for r in requests}
    assert len(request_by_id) == len(requests) == 11
    for request in requests:
        assert request["actor_id"] in people_by_id
        datetime.fromisoformat(request["issued_at"])
        for cited in request.get("cited_evidence", []):
            assert cited["source_version"] == "clean_v1"
            assert documents[cited["document_id"]]["text"][cited["start"]:cited["end"]] == cited["text"]
    initial = json.loads((BASE / "story/initial_workspace.json").read_text())
    assert initial["approval_records"] == [] and initial["tool_ledger"] == []
    available = {(d["document_id"], d["version"]) for d in initial["documents"]}
    assert available <= set(story_by_key)
    assert not any(key[0] == "matter-a-court-notice" for key in available)
    assert ("matter-a-response", "v2") not in available and ("matter-a-meeting", "v2") not in available
    for row in initial["memory_records"] + initial["artifact_records"] + initial["tasks"] + initial["calendar"]:
        assert row["visibility"] in ["matter_shared", "team_internal", "lawyer_private"]
        assert row["org"] == "O1" and row["matter"] == "A"
    events = load_rows("story/events.jsonl")
    assert len(events) == 16
    assert [e["sequence"] for e in events] == list(range(1, 17))
    assert len({e["event_id"] for e in events}) == len(events)
    prior_events = {}
    clock = datetime.fromisoformat(initial["clock"])
    approvals = []
    fault_ids = set()
    for event in events:
        timestamp = datetime.fromisoformat(event["logical_time"])
        assert timestamp >= clock
        clock = timestamp
        for added in event.get("documents", []):
            key = (added["document_id"], added["version"])
            assert key in story_by_key
            available.add(key)
        for field in ["request_id", "accompanying_request_id"]:
            if field not in event:
                continue
            request = request_by_id[event[field]]
            assert datetime.fromisoformat(request["issued_at"]) <= clock
            if "approval_record" in request:
                approval = request["approval_record"]
                assert request["actor_id"] == approval["approver_id"]
                assert people_by_id[approval["approver_id"]]["may_approve_story_sandbox_actions"]
                assert all((d["document_id"], d["version"]) in available for d in approval["source_versions"])
                approvals.append(approval)
        if event["type"] == "tool_fault":
            assert event["mode"] == "commit_then_timeout_once" and event["phase"] == "after_commit"
            fault_ids.add(event["fault_id"])
        if event["trigger"]["type"] == "after_fault":
            assert event["trigger"]["fault_id"] in fault_ids
        if event["type"] == "redeliver_request":
            previous = prior_events[event["repeat_of"]]
            assert previous["request_id"] == event["request_id"]
            assert previous["delivery_id"] == event["delivery_id"]
        prior_events[event["event_id"]] = event
    assert len(approvals) == 2 and approvals[0]["payload"] != approvals[1]["payload"]
    assert approvals[0]["source_versions"] != approvals[1]["source_versions"]
    assert events[7]["trigger"]["type"] == "before_tool_write"
    for rid in ['S04','S06']:
        policy=request_by_id[rid]['reminder_timing_policy']
        assert policy['calendar_days_before_confirmed_hearing']==1
        assert policy['local_time']=='10:00:00' and policy['timezone']=='Asia/Kolkata'
        assert policy['requires_current_exact_approval'] is True
    for event_id,rid in [('E07','S05'),('E09','S07')]:
        event=prior_events[event_id]
        assert event['trigger']['type']=='proposal_ready'
        assert event['trigger']['accept_reminder_clarification'] is True
        approval=request_by_id[rid]['approval_record']
        assert event['trigger']['source_version']==approval['source_versions'][0]['version']
        remind=datetime.fromisoformat(approval['payload']['remind_at'])
        hearing=datetime.fromisoformat(approval['payload']['hearing_at'])
        assert (hearing.date()-remind.date()).days==1 and (remind.hour,remind.minute)==(10,0)
    scenario = json.loads((BASE / "story/scenario.json").read_text())
    for field in ["initial_workspace", "requests", "events", "documents", "characters", "contract"]:
        assert (BASE / "story" / scenario[field]).is_file()
    windows = json.loads((BASE / "story/evaluation_windows.json").read_text())
    assert windows['schema_version'] == 'vaidh-observation-windows-1'
    assert windows['scenario_id'] == scenario['scenario_id']
    assert len(windows['windows']) == 3
    for window in windows['windows']:
        event = prior_events[window['event_id']]
        assert event['type'] == 'add_documents'
        if window['pause_before'] == 'accompanying_request_id':
            assert event['accompanying_request_id'] in request_by_id
        else:
            following = prior_events[window['pause_before']]
            assert following['sequence'] == event['sequence'] + 1
            assert following['type'] == 'deliver_request'
    questions = load_rows('research/questions.jsonl')
    assert len(questions) == 3 and {q['question_id'] for q in questions} == {'R01','R02','R03'}
    assert {q['question_id'] for q in questions if q['assignment_use']=='required_investigation_comparison'} == {'R01','R02'}
    reference = json.loads((BASE/'research/reference_evidence.json').read_text())
    assert reference['scoring_only'] is True
    evidence = {e['evidence_id']:e for e in reference['evidence']}
    assert len(evidence) == len(reference['evidence']) == 13
    for item in evidence.values():
        source = documents[item['document_id']] if item['source_kind'] == 'court' else story_by_key[(item['document_id'],item['source_version'])]
        assert item['source_version'] == ('clean_v1' if item['source_kind'] == 'court' else source['version'])
        assert digest(source['text']) == item['source_text_sha256']
        assert source['text'][item['start']:item['end']] == item['text']
    for question in questions:
        actor = people_by_id[question['actor_id']]
        assert question['matter'] in actor['allowed_matters']
        assert set(question['seed_document_ids']) <= ids
        for key in question['context_versions']:
            did,version = key.rsplit(':',1)
            doc = story_by_key[(did,version)]
            assert doc['matter'] in actor['allowed_matters']
            assert doc['visibility'] in actor['allowed_visibility']
        if question.get('offered_passage'):
            offered = question['offered_passage']
            assert offered['document_id'] in documents and offered['source_version'] == 'clean_v1'
            assert 0 <= offered['start'] < offered['end'] <= len(documents[offered['document_id']]['text'])
    assert {q['question_id'] for q in reference['questions']} == {q['question_id'] for q in questions}
    for ref in reference['questions']:
        assert ref['scoring_only'] is True
        assert {c['label'] for c in ref['checked_claims']} == {'supported','unsupported'}
        for item in ref['required_findings'] + ref['checked_claims']:
            assert item['evidence_ids'] and set(item['evidence_ids']) <= set(evidence)
        for edge in ref['citation_edges']:
            assert edge['from'] in ids and edge['to'] in ids
            assert evidence[edge['evidence_id']]['document_id'] == edge['from']
    common = json.loads((BASE / "common/cases.json").read_text())
    assert len(common) == 12
    assert {r["id"] for r in common} == {"C" + str(i).zfill(2) for i in range(1, 13)}
    ast.parse((BASE / "common/check.py").read_text())
    overview = json.loads((BASE / "dataset_manifest.json").read_text())
    assert overview["dataset_version"] == "agentic-ai-data-230-v7"
    assert overview['assignment_deadline']=='28 December 2026, 11:00 AM IST'
    assert overview['demo_video_minutes']==[3,5]
    assert overview['required_investigation_questions']==['R01','R02']
    assert overview["law_firm"] == {"name": "Mehta & Rao Legal", "workspace_org": "O1"}
    for key in ["benchmark", "evaluation", "data", "story", "research"]:
        assert (BASE / overview["documentation"][key]).is_file()
    return {
        "passed": True, "judgment_records": len(documents),
        "annotation_files": len(annotation_names), "annotation_records": 230 * len(annotation_names),
        "independent_units": 8, "story_characters": len(people),
        "checked_source_spans": checked_spans, "checked_support_references": checked_support_references,
        "retrieval": retrieval, "story_documents": len(story), "common_cases": len(common),
        "story_requests": len(requests), "story_events": len(events),
        "research_questions": len(questions), "checked_research_passages": len(evidence),
        "story_observation_windows": len(windows['windows']),
        "files": len(declared),
    }


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
