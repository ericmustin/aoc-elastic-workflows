#!/usr/bin/env python3
"""Generate elastic/dashboards/aoc-dashboard.json (Kibana Dashboards API payload, ES|QL panels)."""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "elastic" / "dashboards" / "aoc-dashboard.json"
T = "WHERE @timestamp >= ?_tstart AND @timestamp <= ?_tend"
TRACES = ("FROM traces-agent_builder.otel-default | " + T +
          " AND attributes.gen_ai.conversation.id IS NOT NULL"
          " | EVAL conversation_hash = attributes.gen_ai.conversation.id, is_llm = name LIKE \"chat *\","
          " is_tool = name LIKE \"execute_tool*\", d_s = duration / 1e9"
          " | LOOKUP JOIN aoc-runs ON conversation_hash | WHERE puzzle IS NOT NULL")

VERDICT_COLORS = {
    "correct": "#54B399", "already_solved": "#98A2B3", "dry_run": "#B0B8C5",
    "wrong": "#E7664C", "too_high": "#DA8B45", "too_low": "#D6BF57",
    "example_fail": "#6092C0", "runtime_error": "#9170B8", "duplicate_answer": "#D36086",
    "rate_limited": "#B9A888", "dry_run_correct": "#A6D6C3", "dry_run_wrong": "#F0B8A8",
}


def esql(q):
    return {"type": "esql", "query": q}


def metric(pid, x, w, title, desc, query, col, fmt=None):
    m = {"column": col, "type": "primary", "color": {"type": "auto"},
         "format": fmt or {"type": "number", "decimals": 0, "compact": True}}
    return {"id": pid, "type": "vis", "grid": {"x": x, "y": 5, "w": w, "h": 6},
            "config": {"type": "metric", "title": title, "description": desc, "sampling": 1,
                       "ignore_global_filters": False, "data_source": esql(query),
                       "styling": {"density": "default", "primary": {"position": "bottom",
                                   "labels": {"alignment": "left"}, "value": {"alignment": "right", "sizing": "auto"}}},
                       "metrics": [m]}}


AXIS = {"x": {"title": {"visible": False}, "ticks": {"visible": True}, "grid": {"visible": False},
              "labels": {"orientation": "horizontal"}, "scale": "ordinal", "domain": {"type": "fit", "rounding": False}},
        "y": {"title": {"visible": True}, "ticks": {"visible": True}, "grid": {"visible": True},
              "labels": {"orientation": "horizontal"}, "scale": "linear", "domain": {"type": "full", "rounding": True}}}


def bars(pid, grid, title, desc, query, x, ys, layer_type="bar", breakdown=None, colors=None):
    layer = {"sampling": 1, "ignore_global_filters": False, "data_source": esql(query), "type": layer_type,
             "x": {"column": x, "label": "puzzle"},
             "y": [{"column": c, "label": l, "axis": "y"} for c, l in ys]}
    if breakdown:
        layer["breakdown_by"] = {"column": breakdown, "color": {"mode": "categorical", "palette": "default", "mapping": [
            {"values": [k], "color": {"type": "color_code", "value": v}} for k, v in (colors or {}).items()]}}
    return {"id": pid, "type": "vis", "grid": grid,
            "config": {"type": "xy", "title": title, "description": desc,
                       "legend": {"visibility": "visible", "placement": "outside", "position": "bottom",
                                  "layout": {"type": "grid", "truncate": {"max_lines": 1}}},
                       "axis": AXIS,
                       "styling": {"overlays": {"partial_buckets": {"visible": False}, "current_time_marker": {"visible": False}},
                                   "bars": {"minimum_height": 1, "data_labels": {"visible": False}}},
                       "layers": [layer]}}


def table(pid, grid, title, desc, query, rows, metrics=()):
    return {"id": pid, "type": "vis", "grid": grid,
            "config": {"type": "data_table", "title": title, "description": desc, "sampling": 1,
                       "ignore_global_filters": False, "data_source": esql(query),
                       "metrics": [{"column": c, "label": l, "visible": True, "alignment": "right"} for c, l in metrics],
                       "rows": [{"column": c, "label": l, "visible": True, "alignment": "left", "click_filter": cf}
                                for c, l, cf in rows]}}


INTRO = """### 🎄 Advent of Code, solved by Elastic Workflows + Agent Builder
**[AoC - Nightly solver](/app/workflows/aoc-nightly)** runs at 00:01 and 00:30 US Eastern (puzzles unlock at midnight EST) and calls
**[AoC - Solve puzzle part](/app/workflows/aoc-solve-part)** for each unsolved part. That workflow fetches the puzzle and caches the input in `aoc-inputs`, then asks the
**[aoc-solver agent](/app/agent_builder/agents/aoc-solver)** for a Python program. The agent tests the program on the puzzle's example through its `aoc.run_python` workflow tool.
**[AoC - Run Python](/app/workflows/aoc-run-python)** runs the code on GitHub Actions, in a container with no network. The workflow checks the example, runs the real input, submits the answer, parses the verdict and retries with feedback.
Every attempt is logged in `aoc-runs`. The *Agent work* panels join those attempts to Agent Builder's OTel traces (`traces-agent_builder.otel-default`)."""

panels = [
    {"id": "intro", "type": "markdown", "grid": {"x": 0, "y": 0, "w": 48, "h": 5},
     "config": {"content": INTRO, "settings": {"open_links_in_new_tab": False}}},
    metric("stars", 0, 8, "Stars ⭐", "Distinct puzzle parts with a correct answer (or already solved).",
           f"FROM aoc-runs | {T} | WHERE verdict IN (\"correct\", \"already_solved\") | STATS `Stars ⭐` = COUNT_DISTINCT(puzzle)",
           "Stars ⭐"),
    metric("solutions", 8, 8, "Programs generated", "Agent attempts (each is one Agent Builder conversation).",
           f"FROM aoc-runs | {T} | WHERE conversation_id IS NOT NULL | STATS `Programs generated` = COUNT(*)",
           "Programs generated"),
    metric("first_try", 16, 8, "Solved on first attempt", "Share of correct parts whose first program was right.",
           f"FROM aoc-runs | {T} | WHERE verdict == \"correct\" | STATS ok = COUNT(*) WHERE attempt == 1, n = COUNT(*)"
           " | EVAL `First-try rate` = TO_DOUBLE(ok) / n | KEEP `First-try rate`",
           "First-try rate", {"type": "percent", "decimals": 0, "compact": False}),
    metric("median_solve", 24, 8, "Median time to solve", "Median minutes from workflow start to an accepted answer.",
           f"FROM aoc-runs | {T} | WHERE verdict == \"correct\" | STATS m = MEDIAN(run_elapsed_s)"
           " | EVAL `Median minutes to solve` = ROUND(m / 60.0, 1) | KEEP `Median minutes to solve`",
           "Median minutes to solve", {"type": "number", "decimals": 1, "compact": False}),
    metric("tokens", 32, 8, "LLM tokens", "Input + output tokens across all agent attempts.",
           f"FROM aoc-runs | {T} | STATS `LLM tokens` = SUM(tokens_in) + SUM(tokens_out)", "LLM tokens"),
    metric("sandbox_runs", 40, 8, "Sandbox tool calls by agent", "Times the agent ran its own code on examples (from traces).",
           TRACES + " | STATS `Agent sandbox calls` = COUNT(*) WHERE is_tool", "Agent sandbox calls"),
    bars("attempts", {"x": 0, "y": 11, "w": 24, "h": 13}, "Attempts per puzzle part, by outcome",
         "Each bar segment is one attempt and its verdict: AoC's reply, or the workflow's own check (example_fail, runtime_error, duplicate_answer).",
         f"FROM aoc-runs | {T} | WHERE attempt IS NOT NULL | STATS attempts = COUNT(*) BY puzzle, verdict | SORT puzzle",
         "puzzle", [("attempts", "attempts")], "bar_stacked", "verdict", VERDICT_COLORS),
    bars("solve_time", {"x": 24, "y": 11, "w": 24, "h": 13}, "Minutes to solve each part",
         "Wall-clock minutes from the solve workflow's start to AoC accepting the answer, including retries and cooldowns.",
         f"FROM aoc-runs | {T} | WHERE verdict == \"correct\" | STATS minutes = ROUND(MAX(run_elapsed_s) / 60.0, 1) BY puzzle | SORT puzzle",
         "puzzle", [("minutes", "minutes")]),
    bars("agent_work", {"x": 0, "y": 24, "w": 24, "h": 13}, "Agent work per puzzle part (Agent Builder traces)",
         "LLM calls and sandbox tool calls the aoc-solver agent made, from OTel spans joined to aoc-runs on the hashed conversation id.",
         TRACES + " | STATS `LLM calls` = COUNT(*) WHERE is_llm, `sandbox tool calls` = COUNT(*) WHERE is_tool BY puzzle | SORT puzzle",
         "puzzle", [("LLM calls", "LLM calls"), ("sandbox tool calls", "sandbox tool calls")]),
    bars("tokens_by_puzzle", {"x": 24, "y": 24, "w": 24, "h": 13}, "Tokens per puzzle part",
         "Input tokens (most are cached prompt) and output tokens summed over all attempts.",
         f"FROM aoc-runs | {T} | WHERE tokens_in IS NOT NULL | STATS `input tokens` = SUM(tokens_in), `output tokens` = SUM(tokens_out) BY puzzle | SORT puzzle",
         "puzzle", [("input tokens", "input tokens"), ("output tokens", "output tokens")], "bar_stacked"),
    table("attempt_log", {"x": 0, "y": 37, "w": 48, "h": 15}, "Attempt log",
          "Every attempt, newest first (event: submitted, replay or dry_run). sandbox run links to the GitHub Actions run that executed the program. Code is stored in aoc-runs.code.",
          f"FROM aoc-runs | {T} | WHERE attempt IS NOT NULL OR verdict == \"already_solved\" | EVAL minutes = ROUND(run_elapsed_s / 60.0, 1), tokens = tokens_in + tokens_out"
          " | SORT @timestamp DESC | LIMIT 200"
          " | KEEP @timestamp, puzzle, attempt, event, verdict, answer, example_ok, exec_ms, minutes, tokens, approach, aoc_message, sandbox, sandbox_run_url, workflow_run_id",
          [("@timestamp", "time", False), ("puzzle", "puzzle", True), ("event", "event", True), ("verdict", "verdict", True),
           ("answer", "answer", False), ("example_ok", "example passed", False), ("approach", "approach", False),
           ("aoc_message", "AoC says", False), ("sandbox", "sandbox", True), ("sandbox_run_url", "sandbox run", False),
           ("workflow_run_id", "workflow run", False)],
          [("attempt", "attempt"), ("exec_ms", "run ms"), ("minutes", "minutes"), ("tokens", "tokens")]),
    table("agent_spans", {"x": 0, "y": 52, "w": 24, "h": 14}, "Agent trace per attempt",
          "Per Agent Builder conversation: LLM time, total agent time, LLM and tool calls (traces-agent_builder.otel-default).",
          TRACES + " | STATS `LLM s` = SUM(d_s) WHERE is_llm, `agent s` = MAX(d_s) WHERE name LIKE \"invoke_agent*\","
          " `LLM calls` = COUNT(*) WHERE is_llm, `tool calls` = COUNT(*) WHERE is_tool BY puzzle, attempt, conversation_hash"
          " | EVAL `LLM s` = ROUND(`LLM s`, 1), `agent s` = ROUND(`agent s`, 1) | SORT puzzle, attempt",
          [("puzzle", "puzzle", True), ("conversation_hash", "trace conversation id", False)],
          [("attempt", "attempt"), ("LLM calls", "LLM calls"), ("tool calls", "tool calls"), ("LLM s", "LLM s"), ("agent s", "agent s")]),
    table("workflow_runs", {"x": 24, "y": 52, "w": 24, "h": 14}, "Workflow runs",
          "Executions of the AoC workflows (.workflows-executions).",
          "FROM .workflows-executions | WHERE startedAt >= ?_tstart AND startedAt <= ?_tend AND workflowId LIKE \"aoc-*\""
          " | EVAL seconds = ROUND(duration / 1000.0, 1) | SORT startedAt DESC | LIMIT 100 | KEEP startedAt, workflowId, status, triggeredBy, seconds",
          [("startedAt", "started", False), ("workflowId", "workflow", True), ("status", "status", True), ("triggeredBy", "trigger", False)],
          [("seconds", "seconds")]),
]

dashboard = {
    "id": "aoc-elastic-workflows",
    "data": {
        "title": "Advent of Code · Workflows + Agent Builder",
        "description": "Auto-solving Advent of Code with Elastic Workflows, Agent Builder and a sandboxed code runner.",
        "tags": [],
        "time_range": {"from": "now-30d", "to": "now"},
        "refresh_interval": {"pause": False, "value": 60000},
        "filters": [],
        "pinned_panels": [],
        "options": {"auto_apply_filters": True, "hide_panel_titles": False, "hide_panel_borders": False,
                    "use_margins": True, "sync_colors": True, "sync_tooltips": True, "sync_cursor": True},
        "panels": panels,
    },
}
OUT.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n")
print(f"wrote {OUT}")
