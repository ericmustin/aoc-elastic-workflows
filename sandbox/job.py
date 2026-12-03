#!/usr/bin/env python3
"""GitHub Actions side of the "github" sandbox. Standard library only, no credentials.

  job.py prepare DIR  write the dispatched program and stdin (workflow_dispatch inputs, read
                      from $GITHUB_EVENT_PATH) to DIR/in. Prints only sizes.
  job.py run     DIR  run DIR/in/solution.py with DIR/in/input.txt on stdin inside a
                      locked-down container: no network, read-only rootfs, no capabilities,
                      unprivileged user, memory/pids/file-size limits, wall-clock timeout.
                      Only DIR/in is mounted (read-only); no tokens or env are passed in.
  job.py emit    DIR  print the result as one base64 line between markers, which the Elastic
                      workflow reads from the job log. Base64 means the program's output can
                      never inject GitHub workflow commands (::set-output, ::add-mask, ...).
"""

import base64
import json
import os
import pathlib
import re
import subprocess
import sys
import time

MAX_STDOUT = 16 * 1024   # tail kept; the answer is the last line
MAX_STDERR = 8 * 1024
MAX_TIMEOUT_S = 120
MEM = "1536m"
BEGIN, END = "##AOC_RESULT_BEGIN##", "##AOC_RESULT_END##"


def job_id():
    jid = os.environ.get("JOB_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", jid):
        sys.exit("invalid JOB_ID")
    return jid


# ------------------------------------------------------------------ prepare
def prepare(d: pathlib.Path):
    inputs = json.loads(pathlib.Path(os.environ["GITHUB_EVENT_PATH"]).read_text()).get("inputs") or {}
    code, stdin = inputs.get("code") or "", inputs.get("input") or ""
    if not code.strip():
        sys.exit("no code in the dispatch inputs")
    inp = d / "in"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "solution.py").write_text(code)
    (inp / "input.txt").write_text(stdin)
    try:
        t = int(float(inputs.get("timeout_s") or 60))
    except ValueError:
        t = 60
    (d / "meta.json").write_text(json.dumps({"timeout_s": max(1, min(t, MAX_TIMEOUT_S))}))
    for p in (inp, inp / "solution.py", inp / "input.txt"):
        p.chmod(0o755 if p.is_dir() else 0o644)
    print(f"job {job_id()}: {len(code)} bytes of code, {len(stdin)} bytes of input, timeout {t}s")


# ------------------------------------------------------------------ run
def run(d: pathlib.Path):
    meta = json.loads((d / "meta.json").read_text())
    t = meta["timeout_s"]
    name = f"aoc-{job_id()}"
    cmd = [
        "docker", "run", "--name", name, "-i",
        "--network", "none",
        "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
        "--user", "65534:65534",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "128",
        "--memory", MEM, "--memory-swap", MEM,
        "--cpus", "2",
        "--ulimit", "fsize=16777216:16777216", "--ulimit", "nofile=256:256",
        "-v", f"{d / 'in'}:/job:ro",
        "-w", "/tmp",
        "-e", "HOME=/tmp", "-e", "PYTHONHASHSEED=0", "-e", "PYTHONDONTWRITEBYTECODE=1",
        os.environ["IMAGE"],
        "timeout", "-k", "2", str(t), "python", "-I", "/job/solution.py",
    ]
    timed_out = oom = False
    start = time.monotonic()
    with open(d / "in" / "input.txt", "rb") as stdin:
        try:
            p = subprocess.run(cmd, stdin=stdin, capture_output=True, timeout=t + 30)
            rc, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:  # container did not stop by itself
            subprocess.run(["docker", "kill", name], capture_output=True)
            rc, out, err, timed_out = -9, e.stdout or b"", e.stderr or b"", True
    dur = int((time.monotonic() - start) * 1000)
    insp = subprocess.run(["docker", "inspect", "-f", "{{.State.OOMKilled}}", name], capture_output=True, text=True)
    oom = insp.stdout.strip() == "true"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    if rc == 124:
        timed_out = True
    if timed_out:
        err += f"\n[sandbox] timed out after {t}s".encode()
    if oom:
        err += f"\n[sandbox] killed: out of memory ({MEM} limit)".encode()
    res = {
        "stdout": out[-MAX_STDOUT:].decode(errors="replace"),
        "stderr": err[-MAX_STDERR:].decode(errors="replace"),
        "exit_code": rc, "timed_out": timed_out, "oom_killed": oom, "duration_ms": dur,
        "python": os.environ.get("PY_VERSION"),
    }
    (d / "result.json").write_text(json.dumps(res))
    print(f"exit_code={rc} timed_out={timed_out} oom_killed={oom} duration_ms={dur} "
          f"stdout_bytes={len(out)} stderr_bytes={len(err)}")


# ------------------------------------------------------------------ emit
def emit(d: pathlib.Path):
    res_f = d / "result.json"
    if res_f.exists():
        res = json.loads(res_f.read_text())
    else:  # prepare or run failed before producing a result
        res = {"stdout": "", "stderr": "[sandbox] runner error before the program finished; see the GitHub Actions run",
               "exit_code": -1, "timed_out": False, "oom_killed": False, "duration_ms": 0}
    res["job_id"] = job_id()
    res["runner"] = f"github-actions/{os.environ.get('ImageOS', '')}"
    blob = base64.b64encode(json.dumps(res).encode()).decode()
    print(f"{BEGIN} {blob} {END}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("prepare", "run", "emit"):
        sys.exit(__doc__)
    {"prepare": prepare, "run": run, "emit": emit}[sys.argv[1]](pathlib.Path(sys.argv[2]))
