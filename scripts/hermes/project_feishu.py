#!/usr/bin/env python3
"""Foreground supervisor entry for the project-only Feishu chat gateway."""
import argparse,os,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"prism_backend"))
from fastapi_app.services.feishu_project import prepare_gateway

def main():
 parser=argparse.ArgumentParser();parser.add_argument("--run",action="store_true",required=True);parser.parse_args()
 try:command,env,home=prepare_gateway()
 except ValueError:
  print("Project Feishu binding incomplete: configure runtime-data/feishu/.env or PRISM_FEISHU_* ; no gateway started.",file=sys.stderr)
  if os.getenv("PRISM_FEISHU_IDLE_WITHOUT_CREDENTIALS","").strip().lower() in {"1","true","yes","on"}:
   print("Project Feishu gateway idling without credentials.",file=sys.stderr)
   ready=os.getenv("PRISM_GATEWAY_READY_FILE","").strip()
   if ready:
    with open(ready,"w",encoding="utf-8") as handle: handle.write("idle\n")
   while True: time.sleep(3600)
  return 2
 # Keep stdout/stderr under the caller's project supervisor; no shell or visible helper window.
 return subprocess.call(command,cwd=ROOT,env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
if __name__=="__main__":raise SystemExit(main())
