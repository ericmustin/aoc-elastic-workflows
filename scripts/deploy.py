#!/usr/bin/env python3
"""Idempotently deploy the AoC solver to an Elastic (Serverless) project.

Creates/updates: indices, HTTP connectors (secrets live only in the connectors),
a check that the GitHub dispatch token can see the repo's aoc-run workflow,
the Agent Builder agent, all workflows in elastic/workflows, and the dashboard.

Usage:  python3 scripts/deploy.py [--only indices,github,connectors,agent,workflows,dashboard]
Reads .env in the repo root (see .env.example). Standard library only.
"""

import argparse
import json
import os
import pathlib
import re
import ssl
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
ELASTIC = ROOT / "elastic"


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if m:
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            env[m.group(1)] = v
    env.update({k: v for k, v in os.environ.items() if k in env and v})
    for k in ("KIBANA_URL", "ES_URL", "ELASTIC_API_KEY", "AOC_SESSION", "AOC_GITHUB_REPO", "AOC_GITHUB_DISPATCH_TOKEN"):
        if not env.get(k):
            sys.exit(f"missing {k} in .env")
    env.setdefault("AOC_USER_AGENT", "aoc-elastic-workflows/0.1")
    env.setdefault("AOC_YEAR", "2026")
    env.setdefault("AOC_INFERENCE_ID", ".anthropic-claude-5.5-opus-chat_completion")
    return env


ENV = load_env()


def _ssl_ctx():
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs():  # python.org macOS builds ship without a CA bundle
        for cafile in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
            if os.path.exists(cafile):
                ctx.load_verify_locations(cafile)
                break
    return ctx


SSL = _ssl_ctx()


def call(base, method, path, body=None, ok=(200, 201, 204), raw=None, headers=None):
    h = {"Authorization": f"ApiKey {ENV['ELASTIC_API_KEY']}", "kbn-xsrf": "true"}
    data = None
    if raw is not None:
        data = raw
    elif body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(ENV[base].rstrip("/") + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120, context=SSL) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt.strip().startswith(("{", "[")) else txt)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        if e.code in ok:
            return e.code, txt
        return e.code, txt


def kb(method, path, body=None, **kw):
    return call("KIBANA_URL", method, path, body, **kw)


def es(method, path, body=None, **kw):
    return call("ES_URL", method, path, body, **kw)


def step(msg):
    print(f"• {msg}", flush=True)


# ---------------------------------------------------------------- indices
def deploy_indices():
    for f in sorted((ELASTIC / "pipelines").glob("*.json")):
        st, r = es("PUT", f"/_ingest/pipeline/{f.stem}", json.loads(f.read_text()))
        step(f"pipeline {f.stem}: {st}")
        if st >= 300:
            sys.exit(f"pipeline {f.stem} failed: {r}")
    for f in sorted((ELASTIC / "indices").glob("*.json")):
        name = f.stem
        spec = json.loads(f.read_text())
        st, _ = es("HEAD", f"/{name}")
        if st == 200:
            st, r = es("PUT", f"/{name}/_mapping", spec["mappings"])
            step(f"index {name}: mapping updated ({st})")
        else:
            st, r = es("PUT", f"/{name}", spec)
            step(f"index {name}: created ({st})")
        if st >= 300:
            sys.exit(f"index {name} failed: {r}")


# ---------------------------------------------------------------- connectors
def connectors():
    return {
        "aoc-github": {
            "name": "GitHub API (dispatch the aoc-run sandbox workflow)",
            "connector_type_id": ".http",
            "config": {"url": "https://api.github.com", "hasAuth": False, "authType": None,
                       "headers": {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                                   "User-Agent": ENV["AOC_USER_AGENT"]}},
            "secrets": {"secretHeaders": {"Authorization": f"Bearer {ENV['AOC_GITHUB_DISPATCH_TOKEN']}"}},
        },
        "aoc-adventofcode": {
            "name": "Advent of Code (session cookie)",
            "connector_type_id": ".http",
            "config": {"url": "https://adventofcode.com", "hasAuth": False, "authType": None,
                       "headers": {"User-Agent": ENV["AOC_USER_AGENT"]}},
            "secrets": {"secretHeaders": {"Cookie": f"session={ENV['AOC_SESSION']}"}},
        },
    }


def deploy_connectors():
    for cid, c in connectors().items():
        st, _ = kb("GET", f"/api/actions/connector/{cid}")
        if st == 200:
            body = {k: c[k] for k in ("name", "config", "secrets")}
            st, r = kb("PUT", f"/api/actions/connector/{cid}", body)
            step(f"connector {cid}: updated ({st})")
        else:
            st, r = kb("POST", f"/api/actions/connector/{cid}", c)
            step(f"connector {cid}: created ({st})")
        if st >= 300:
            sys.exit(f"connector {cid} failed: {r}")


# ---------------------------------------------------------------- github runner
def deploy_github():
    """Check the dispatch token can see the repo's aoc-run workflow (runs nothing)."""
    repo = ENV["AOC_GITHUB_REPO"]

    def gh_api(method, path, body=None):
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None, headers={
            "Authorization": f"Bearer {ENV['AOC_GITHUB_DISPATCH_TOKEN']}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": ENV["AOC_USER_AGENT"]})
        with urllib.request.urlopen(req, timeout=30, context=SSL) as resp:
            txt = resp.read()
            return json.loads(txt) if txt.strip() else {}

    try:
        wf = gh_api("GET", "/actions/workflows/aoc-run.yml")
        step(f"github: dispatch token can see workflow '{wf['name']}' ({wf['state']})")
    except urllib.error.HTTPError as e:
        sys.exit(f"AOC_GITHUB_DISPATCH_TOKEN cannot read {repo}/.github/workflows/aoc-run.yml: HTTP {e.code} "
                 "(push the repo and enable Actions first; the token needs Actions: read and write on this repo)")
    # build the sandbox image once, so aoc-run pulls it instead of building it on every run
    runs = gh_api("GET", "/actions/workflows/sandbox-image.yml/runs?status=success&per_page=1")
    if runs.get("total_count", 0) == 0:
        gh_api("POST", "/actions/workflows/sandbox-image.yml/dispatches", {"ref": "main"})
        step("github: started the sandbox-image workflow (first build, ~1 min)")
    else:
        step("github: sandbox image already built")


# ---------------------------------------------------------------- templating
def render(text):
    """Replace ${AOC_*} placeholders in deployable files with values from .env."""
    def sub(m):
        return ENV.get(m.group(1), m.group(0))
    return re.sub(r"\$\{(AOC_[A-Z_]+)\}", sub, text)


# ---------------------------------------------------------------- agent
def deploy_agent():
    for f in sorted((ELASTIC / "agents" / "tools").glob("*.json")):
        spec = json.loads(render(f.read_text()))
        tid = spec["id"]
        st, _ = kb("GET", f"/api/agent_builder/tools/{tid}")
        if st == 200:
            st, r = kb("PUT", f"/api/agent_builder/tools/{tid}", {k: v for k, v in spec.items() if k not in ("id", "type")})
            step(f"tool {tid}: updated ({st})")
        else:
            st, r = kb("POST", "/api/agent_builder/tools", spec)
            step(f"tool {tid}: created ({st})")
        if st >= 300:
            sys.exit(f"tool {tid} failed: {r}")
    for f in sorted((ELASTIC / "agents").glob("*.json")):
        spec = json.loads(render(f.read_text()))
        aid = spec["id"]
        st, _ = kb("GET", f"/api/agent_builder/agents/{aid}")
        if st == 200:
            body = {k: v for k, v in spec.items() if k != "id"}
            st, r = kb("PUT", f"/api/agent_builder/agents/{aid}", body)
            step(f"agent {aid}: updated ({st})")
        else:
            st, r = kb("POST", "/api/agent_builder/agents", spec)
            step(f"agent {aid}: created ({st})")
        if st >= 300:
            sys.exit(f"agent {aid} failed: {r}")


# ---------------------------------------------------------------- workflows
def deploy_workflows():
    # sub-workflows first (files are numbered), so parents validate against existing ids
    for f in sorted((ELASTIC / "workflows").glob("*.yaml")):
        wid = re.sub(r"^\d+-", "", f.stem)
        yaml = render(f.read_text())
        st, _ = kb("GET", f"/api/workflows/workflow/{wid}")
        if st == 200:
            st, r = kb("PUT", f"/api/workflows/workflow/{wid}", {"yaml": yaml})
            verb = "updated"
        else:
            st, r = kb("POST", "/api/workflows/workflow", {"yaml": yaml, "id": wid})
            verb = "created"
        valid = r.get("valid", True) if isinstance(r, dict) else True
        errs = r.get("validationErrors") if isinstance(r, dict) else None
        step(f"workflow {wid}: {verb} ({st}){'' if valid and not errs else ' INVALID: ' + json.dumps(errs)[:1500]}")
        if st >= 300:
            sys.exit(f"workflow {wid} failed: {r}")


# ---------------------------------------------------------------- dashboard
def deploy_dashboard():
    for f in sorted((ELASTIC / "dashboards").glob("*.json")):
        spec = json.loads(f.read_text())
        did = spec["id"]
        st, r = kb("PUT", f"/api/dashboards/{did}", spec["data"])
        if st == 404:
            st, r = kb("POST", "/api/dashboards", {"id": did, **spec["data"]})
        step(f"dashboard {did}: {st}")
        if st >= 300:
            sys.exit(f"dashboard {did} failed: {json.dumps(r)[:3000] if not isinstance(r, str) else r[:3000]}")
        print(f"  {ENV['KIBANA_URL']}/app/dashboards#/view/{did}")


STAGES = {"indices": deploy_indices, "github": deploy_github, "connectors": deploy_connectors,
          "agent": deploy_agent, "workflows": deploy_workflows, "dashboard": deploy_dashboard}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=",".join(STAGES))
    args = ap.parse_args()
    for name in args.only.split(","):
        name = name.strip()
        STAGES[name]()
    print(f"done. Kibana: {ENV['KIBANA_URL']}/app/workflows")
