import csv, json, os, re, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
SYMBOLS=("BTC-SWAP-USDT","XAU-SWAP-USDT")
JOBS=(("candles","scripts/archive_toobit_history.py","candle",("1m","5m","15m")),("mark15","scripts/archive_toobit_mark_prices.py","mark",("15m",)),("mark1","scripts/archive_toobit_mark_prices_1m.py","mark",("1m",)))
def now(): return datetime.now(timezone.utc).isoformat()
def matrix():
 return [{"feed":k,"market":"BTC/USD" if s.startswith("BTC") else "XAU/USD","symbol":s,"interval":i,"status":"NOT_RUN","rows_fetched":0,"rows_appended":0,"latest_timestamp_utc":None,"error":None} for _,_,k,ints in JOBS for s in SYMBOLS for i in ints]
def parse(r):
 status=str(r.get("status","")).upper()
 if status=="ERROR":
  msg=str(r.get("error","unspecified error")); sym=next((s for s in SYMBOLS if s in msg),None); im=re.search(r"\b(1m|5m|15m)\b",msg)
  return {"symbol":sym,"interval":im.group(1) if im else None,"status":"ERROR","error":msg}
 if not r.get("symbol") or not r.get("interval"): return None
 if status=="NO_NEW_DATA": status="NO_NEW_CLOSED_CANDLES"
 return {"symbol":r["symbol"],"interval":r["interval"],"status":status or "ERROR","rows_fetched":int(r.get("downloaded",0) or 0),"rows_appended":int(r.get("added",0) or 0),"latest_timestamp_utc":r.get("last_candle_utc") or r.get("latest_candle_utc"),"error":r.get("error")}
def latest_archived_timestamp(feed):
    key = "BTC_USDT_PERPETUAL" if feed["symbol"].startswith("BTC") else "XAU_USDT_PERPETUAL"
    if feed["feed"] == "candle":
        root = Path(os.getenv("FANDOGH_HISTORY_DIR", "data/market_history"))
    else:
        root = Path(os.getenv("FANDOGH_MARK_PRICE_HISTORY_DIR", "data/mark_price_history"))
    paths = sorted((root / key / feed["interval"]).glob("*.csv"))
    for path in reversed(paths):
        try:
            with path.open("r", newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            if rows:
                timestamp = int(rows[-1]["time"])
                return datetime.fromtimestamp(timestamp / 1000, timezone.utc).isoformat()
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return None

def main():
 started,epoch=now(),time.time(); feeds,collectors,errors=matrix(),[],[]
 try:
  for name,script,kind,intervals in JOBS:
   t=now(); p=subprocess.run([sys.executable,script],text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT); out=p.stdout or ""; print(out)
   records=[]
   for line in out.splitlines():
    try: r=json.loads(line)
    except (ValueError,TypeError): continue
    if isinstance(r,dict):
     item=parse(r)
     if item: records.append(item)
   if p.returncode: errors.append(name+" exited "+str(p.returncode))
   for item in records:
    found=[f for f in feeds if f["symbol"]==item.get("symbol") and f["interval"]==item.get("interval") and f["feed"]==kind and (name=="candles" or f["interval"] in intervals)]
    if len(found)==1: found[0].update({k:v for k,v in item.items() if k not in ("symbol","interval")})
    else: errors.append(name+" unmatchable feed result: "+str(item))
   for f in feeds:
    if f["feed"]==kind and f["interval"] in intervals and f["status"]=="NOT_RUN":
     f.update(status="ERROR",error=name+" produced no structured feed result"); errors.append(name+" missing "+f["symbol"]+" "+f["interval"])
   collectors.append({"name":name,"script":script,"started_at_utc":t,"finished_at_utc":now(),"exit_code":p.returncode,"status":"SUCCESS" if p.returncode==0 else "ERROR"})
 except Exception as e:
  errors.append(type(e).__name__+": "+str(e))
  for f in feeds:
   if f["status"]=="NOT_RUN": f.update(status="ERROR",error=str(e))
  raise
 finally:
  for f in feeds:
   if f["status"]=="NOT_RUN": f.update(status="ERROR",error="collector ended before feed result")
  report={"schema_version":1,"archive":"TOOBIT_PERPETUAL_CANDLES_AND_MARK_PRICES","read_only":True,"trading_enabled":False,"started_at_utc":started,"finished_at_utc":now(),"duration_seconds":round(time.time()-epoch,3),"run":{"run_id":os.getenv("GITHUB_RUN_ID"),"run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"),"event":os.getenv("GITHUB_EVENT_NAME"),"workflow_ref":os.getenv("GITHUB_WORKFLOW_REF"),"head_sha":os.getenv("GITHUB_SHA")},"collectors":collectors,"feeds":feeds,"collector_errors":errors,"overall_status":"ERROR" if errors or any(f["status"]=="ERROR" for f in feeds) else "SUCCESS","publication":{"status":"PENDING"}}
  Path("toobit_history_collection_run.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
 return 1 if errors or any(f["status"]=="ERROR" for f in feeds) else 0
if __name__=="__main__": raise SystemExit(main())
