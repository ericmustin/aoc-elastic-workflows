#!/usr/bin/env python3
"""Deploy everything in elastic/ to your Elastic project. Safe to re-run.

    python3 deploy.py

Reads .env (copy .env.example). Python 3 standard library only.
"""

import json
import os
import pathlib
import re
import ssl
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
ELASTIC = ROOT / "elastic"


def read_env():
    env = {"AOC_YEAR": "2026", "AOC_USER_AGENT": "aoc-elastic-workflows/0.1",
           "AOC_INFERENCE_ID": ".anthropic-claude-5.5-opus-chat_completion"}
    for line in (ROOT / ".env").read_text().splitlines():
        m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if m and m.group(2).strip("\"'"):
            env[m.group(1)] = m.group(2).strip("\"'")
    for k in ("KIBANA_URL", "ES_URL", "ELASTIC_API_KEY", "AOC_SESSION", "AOC_GITHUB_REPO", "AOC_GITHUB_DISPATCH_TOKEN"):
        if not env.get(k):
            sys.exit(f"Missing {k} in .env (see .env.example)")
    return env


ENV = read_env()
SSL = ssl.create_default_context()
if not SSL.get_ca_certs() and os.path.exists("/etc/ssl/cert.pem"):  # python.org builds on macOS
    SSL.load_verify_locations("/etc/ssl/cert.pem")


def http(url, method="GET", body=None, headers=None):
    """Send a JSON request; return (status, parsed body)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=120, context=SSL) as r:
            status, text = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode()
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def kibana(method, path, body=None):
    return http(ENV["KIBANA_URL"].rstrip("/") + path, method, body,
                {"Authorization": f"ApiKey {ENV['ELASTIC_API_KEY']}", "kbn-xsrf": "true"})


def es(method, path, body=None):
    return http(ENV["ES_URL"].rstrip("/") + path, method, body, {"Authorization": f"ApiKey {ENV['ELASTIC_API_KEY']}"})


def github(method, path, body=None):
    return http(f"https://api.github.com/repos/{ENV['AOC_GITHUB_REPO']}{path}", method, body, {
        "Authorization": f"Bearer {ENV['AOC_GITHUB_DISPATCH_TOKEN']}", "Accept": "application/vnd.github+json",
        "User-Agent": ENV["AOC_USER_AGENT"]})


def fill(text):
    """Replace ${AOC_*} placeholders in the files under elastic/ with values from .env."""
    return re.sub(r"\$\{(AOC_[A-Z_]+)\}", lambda m: ENV.get(m.group(1), m.group(0)), text)


def check(what, status, body):
    print(f"  {what}: {status}")
    if isinstance(body, dict) and body.get("valid") is False:  # workflow YAML problems
        sys.exit(f"{what} is invalid: {json.dumps(body.get('validationErrors'))[:2000]}")
    if status >= 300:
        sys.exit(f"{what} failed: {json.dumps(body)[:2000] if not isinstance(body, str) else body[:2000]}")


def upsert(what, get_path, update, create):
    """PUT `update` if the object exists, otherwise POST `create`. Each is (path, body)."""
    exists = kibana("GET", get_path)[0] == 200
    check(what, *kibana("PUT", *update) if exists else kibana("POST", *create))


def main():
    print("Indices")
    for f in sorted((ELASTIC / "pipelines").glob("*.json")):
        check(f"pipeline {f.stem}", *es("PUT", f"/_ingest/pipeline/{f.stem}", json.loads(f.read_text())))
    for f in sorted((ELASTIC / "indices").glob("*.json")):
        spec = json.loads(f.read_text())
        if es("HEAD", f"/{f.stem}")[0] == 200:
            check(f"index {f.stem} (mapping)", *es("PUT", f"/{f.stem}/_mapping", spec["mappings"]))
        else:
            check(f"index {f.stem}", *es("PUT", f"/{f.stem}", spec))

    print("Connectors (secrets are stored encrypted in the connectors only)")
    connectors = {
        "aoc-adventofcode": {
            "name": "Advent of Code", "connector_type_id": ".http",
            "config": {"url": "https://adventofcode.com", "hasAuth": False, "authType": None,
                       "headers": {"User-Agent": ENV["AOC_USER_AGENT"]}},
            "secrets": {"secretHeaders": {"Cookie": f"session={ENV['AOC_SESSION']}"}},
        },
        "aoc-github": {
            "name": "GitHub (runs the aoc-run sandbox workflow)", "connector_type_id": ".http",
            "config": {"url": "https://api.github.com", "hasAuth": False, "authType": None,
                       "headers": {"Accept": "application/vnd.github+json", "User-Agent": ENV["AOC_USER_AGENT"]}},
            "secrets": {"secretHeaders": {"Authorization": f"Bearer {ENV['AOC_GITHUB_DISPATCH_TOKEN']}"}},
        },
    }
    for cid, c in connectors.items():
        upsert(f"connector {cid}", f"/api/actions/connector/{cid}",
               (f"/api/actions/connector/{cid}", {k: c[k] for k in ("name", "config", "secrets")}),
               (f"/api/actions/connector/{cid}", c))

    print("Agent")
    for f in sorted((ELASTIC / "agents" / "tools").glob("*.json")):
        t = json.loads(fill(f.read_text()))
        upsert(f"tool {t['id']}", f"/api/agent_builder/tools/{t['id']}",
               (f"/api/agent_builder/tools/{t['id']}", {k: v for k, v in t.items() if k not in ("id", "type")}),
               ("/api/agent_builder/tools", t))
    for f in sorted((ELASTIC / "agents").glob("*.json")):
        a = json.loads(fill(f.read_text()))
        upsert(f"agent {a['id']}", f"/api/agent_builder/agents/{a['id']}",
               (f"/api/agent_builder/agents/{a['id']}", {k: v for k, v in a.items() if k != "id"}),
               ("/api/agent_builder/agents", a))

    print("Workflows")
    for f in sorted((ELASTIC / "workflows").glob("*.yaml")):  # numbered: sub-workflows first
        wid, yaml = re.sub(r"^\d+-", "", f.stem), fill(f.read_text())
        upsert(f"workflow {wid}", f"/api/workflows/workflow/{wid}",
               (f"/api/workflows/workflow/{wid}", {"yaml": yaml}),
               ("/api/workflows/workflow", {"yaml": yaml, "id": wid}))

    print("Dashboard")
    for f in sorted((ELASTIC / "dashboards").glob("*.json")):
        d = json.loads(f.read_text())
        status, body = kibana("PUT", f"/api/dashboards/{d['id']}", d["data"])
        if status == 404:
            status, body = kibana("POST", "/api/dashboards", {"id": d["id"], **d["data"]})
        check(f"dashboard {d['id']}", status, body)

    print("GitHub")
    status, wf = github("GET", "/actions/workflows/aoc-run.yml")
    if status != 200:
        sys.exit(f"The token can't see aoc-run.yml in {ENV['AOC_GITHUB_REPO']} (HTTP {status}). Is the repo pushed, "
                 "Actions enabled, and the token given 'Actions: Read and write' on it?")
    print("  token can run aoc-run: ok")
    if github("GET", "/actions/workflows/sandbox-image.yml/runs?status=success&per_page=1")[1].get("total_count", 0) == 0:
        check("first sandbox image build (takes ~1 min)",
              *github("POST", "/actions/workflows/sandbox-image.yml/dispatches", {"ref": "main"}))

    kb = ENV["KIBANA_URL"].rstrip("/")
    print(f"\nDone.\n  Dashboard: {kb}/app/dashboards#/view/aoc-elastic-workflows\n  Workflows: {kb}/app/workflows")


if __name__ == "__main__":
    main()
