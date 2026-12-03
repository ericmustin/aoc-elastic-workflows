#!/usr/bin/env python3
"""Run a deployed workflow and wait for it:  python3 scripts/wf.py <workflow-id> '{"input":"json"}' [--full]"""
import json, sys, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from deploy import kb  # noqa: E402

wid = sys.argv[1]
inputs = json.loads(sys.argv[2]) if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else {}
full = "--full" in sys.argv
st, r = kb("POST", f"/api/workflows/workflow/{wid}/run", {"inputs": inputs})
if st >= 300:
    sys.exit(f"run failed ({st}): {r}")
eid = r.get("workflowExecutionId") or r.get("executionId") or r.get("id")
print(f"execution {eid}", flush=True)
while True:
    st, ex = kb("GET", f"/api/workflows/executions/{eid}?includeOutput=true")
    if isinstance(ex, dict) and ex.get("status") in ("completed", "failed", "cancelled", "timed_out", "skipped"):
        break
    time.sleep(3)
print("status:", ex.get("status"), "| duration ms:", ex.get("duration"))
if ex.get("error"):
    print("error:", json.dumps(ex["error"])[:2000])
print("output:", json.dumps((ex.get("context") or {}).get("output"))[:3000])
for s in ex.get("stepExecutions", []):
    out = json.dumps(s.get("output"))
    print(f"  [{s.get('status')}] {s.get('stepId')} ({s.get('stepType')}) {s.get('executionTimeMs')}ms"
          + (f"\n      out: {out if full else out[:400]}" if s.get("output") is not None else "")
          + (f"\n      err: {json.dumps(s.get('error'))[:600]}" if s.get("error") else ""))
