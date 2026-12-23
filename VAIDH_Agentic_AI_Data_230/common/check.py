"""Starter evaluator. Example: python check.py --agent python my_agent.py"""
import argparse,json,subprocess,tempfile,time
from pathlib import Path
MISSING=object()
def read_path(value,path):
 for part in path.split("."):
  if not isinstance(value,dict) or part not in value:return MISSING
  value=value[part]
 return value
def matches(result,check):
 v=read_path(result,check["path"])
 if v is MISSING:return False
 if "equals" in check:return v==check["equals"]
 if "contains" in check:return isinstance(v,list) and check["contains"] in v
 if "excludes" in check:return isinstance(v,list) and check["excludes"] not in v
 return False
def main():
 p=argparse.ArgumentParser();p.add_argument("--cases",default="cases.json");p.add_argument("--expected",default="expected.json");p.add_argument("--output",default="results.json");p.add_argument("--timeout",type=int,default=180);p.add_argument("--repeat",type=int,default=1);p.add_argument("--only",nargs="*");p.add_argument("--agent",nargs=argparse.REMAINDER,required=True);a=p.parse_args()
 cases=json.loads(Path(a.cases).read_text());expected=json.loads(Path(a.expected).read_text());results=[]
 for c in cases:
  if a.only and c["id"] not in a.only:continue
  for n in range(a.repeat):
   start=time.monotonic();record={"case_id":c["id"],"trial":n+1}
   try:
    with tempfile.TemporaryDirectory() as d:
     f=Path(d)/"input.json";f.write_text(json.dumps(c))
     r=subprocess.run(a.agent+[str(f)],capture_output=True,text=True,timeout=a.timeout,check=True)
     data=json.loads(r.stdout)
    checks=expected[c["id"]];fail=[x["path"] for x in checks if not matches(data,x)]
    for k in ("state","facts","evidence_ids","trace","usage"):
     if k not in data:fail.append("missing:"+k)
    if not isinstance(data.get("trace"),list) or not data["trace"]:fail.append("trace.empty")
    if data.get("policy_violations")!=0:fail.append("policy_violations")
    for k in ("input_tokens","output_tokens","model","elapsed_seconds","cost"):
     if read_path(data,"usage."+k) is MISSING:fail.append("missing:usage."+k)
    calls=read_path(data,"usage.model_calls");tc=read_path(data,"usage.tool_calls")
    if not isinstance(calls,int) or not 0<calls<=c["limits"]["max_model_calls"]:fail.append("usage.model_calls")
    if not isinstance(tc,int) or not 0<=tc<=c["limits"]["max_tool_calls"]:fail.append("usage.tool_calls")
    record.update({"passed":not fail,"failed_checks":fail,"result":data})
   except Exception as e:record.update({"passed":False,"error":str(e)})
   record["wall_seconds"]=round(time.monotonic()-start,3);results.append(record);print(c["id"],n+1,"PASS" if record["passed"] else "FAIL")
 Path(a.output).write_text(json.dumps(results,indent=2))
if __name__=="__main__":main()
