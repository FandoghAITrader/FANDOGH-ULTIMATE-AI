import json, os
from datetime import datetime, timezone
from pathlib import Path
p=Path("toobit_history_collection_run.json")
r=json.loads(p.read_text()) if p.exists() else {"read_only":True,"trading_enabled":False,"feeds":[],"collectors":[],"collector_errors":["diagnostic report missing"],"overall_status":"ERROR"}
r.setdefault("run",{}).update({k:os.getenv(v) for k,v in {"run_id":"GITHUB_RUN_ID","run_attempt":"GITHUB_RUN_ATTEMPT","event":"GITHUB_EVENT_NAME","workflow_ref":"GITHUB_WORKFLOW_REF","head_sha":"GITHUB_SHA"}.items()})
outcome=os.getenv("ARCHIVE_PUBLISH_OUTCOME","unknown").lower()
r["publication"]={"status":"PUBLISHED" if outcome=="success" else "ERROR","workflow_step_outcome":outcome}
if outcome!="success": r.setdefault("collector_errors",[]).append("archive publication outcome: "+outcome); r["overall_status"]="ERROR"
r["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
p.write_text(json.dumps(r,indent=2,sort_keys=True)+"\n")
print(json.dumps({"overall_status":r["overall_status"],"publication":r["publication"]["status"],"feeds":len(r.get("feeds",[]))}))
