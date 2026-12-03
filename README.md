# Advent of Code, solved by Elastic Workflows + Agent Builder

Every night at midnight US Eastern, an Elastic workflow fetches the new Advent of Code puzzle. An
Agent Builder agent writes a Python program, GitHub Actions runs it in a sandbox, and the workflow
submits the answer and retries on wrong answers. Every step shows up in Kibana.

![Dashboard](docs/dashboard.png)

There is almost no code here. It's Elastic configuration (workflows, an agent, indices and a
dashboard), one GitHub workflow that runs the generated programs, and a small `deploy.py` that
uploads it all.

## How it works

1. **AoC - Nightly solver** (`30-aoc-nightly.yaml`) runs at 00:01 and 00:30 US Eastern. It reads
   your AoC calendar and calls the next workflow for each part without a star.
2. **AoC - Solve puzzle part** (`20-aoc-solve-part.yaml`) does the following:
   - Fetches the puzzle and your input (cached in the `aoc-inputs` index).
   - Asks the **aoc-solver** agent for a program. The agent tests its program on the puzzle's
     example with its one tool, `aoc.run_python`.
   - Checks the example, runs the real input and submits the answer.
   - On a wrong answer, it waits out AoC's cooldown and tries again with feedback, up to 4 times.

   Every attempt is logged to the `aoc-runs` index.
3. **AoC - Run Python** (`10-aoc-run-python.yaml`) is the only place code runs. It starts the
   `aoc-run` GitHub workflow with the program and its input. It then waits for the run to finish
   and reads the result from the run's log. One run takes about 25 seconds.
4. The **dashboard** joins `aoc-runs` with Agent Builder's OpenTelemetry traces. It shows tokens,
   LLM calls and tool calls for each puzzle part. Each table row's **⋮** menu opens:
   - the workflow execution
   - the agent conversation, where **View Trace** shows every LLM and tool span
   - the GitHub Actions run that executed the program

## What's in the repo

```
elastic/
  workflows/10-aoc-run-python.yaml   run a program on GitHub Actions, return its output
  workflows/20-aoc-solve-part.yaml   solve one part: puzzle → agent → run → submit → retry
  workflows/30-aoc-nightly.yaml      the schedule: solve every unlocked part
  agents/                            the aoc-solver agent and its aoc.run_python tool
  indices/, pipelines/               aoc-runs (every attempt) and aoc-inputs (cached inputs)
  dashboards/                        the dashboard above
.github/workflows/
  aoc-run.yml                        the sandbox: runs one program per run
  sandbox-image.yml                  builds the sandbox image from sandbox/Dockerfile
sandbox/Dockerfile                   Python 3.12 + numpy, networkx, sympy, z3
deploy.py                            uploads elastic/ to your project (standard library only)
```

## Setup

You need an Elastic Serverless project with Workflows and Agent Builder, an API key for it, and
Python 3.

1. Click **Use this template** to make your own copy of this repo. It can be private.
2. Create a [fine-grained GitHub token](https://github.com/settings/personal-access-tokens/new)
   with access to only your copy and a single permission, **Actions: Read and write**. Elastic
   uses it to start `aoc-run` and read its logs.
3. Copy your AoC `session` cookie: on adventofcode.com, open DevTools → Application → Cookies.
4. `cp .env.example .env` and fill it in.
5. `python3 deploy.py`. The first run also builds the sandbox image on GitHub, which takes about a
   minute.
6. In Kibana, go to **Workflows → AoC - Solve puzzle part → Run** with
   `{"day": 1, "part": 1, "submit": false}` for a dry run. From then on, the nightly workflow runs
   on its own. You can also run it by hand.

To re-solve a part you've already solved, for a demo, run it with `"replay": true`. It never
submits, and it checks the new answer against your accepted one.

## Safety

- **The generated program is sandboxed.** It runs on a fresh GitHub-hosted VM inside a container
  with:
  - no network
  - no credentials or environment
  - a read-only filesystem, with only its code and input mounted
  - memory, process and file-size limits, and a time limit

  Its output reaches the log base64-encoded, so it can't fake a result.
- **Secrets live only in Elastic.** The AoC cookie and the GitHub token are stored encrypted in two
  Elastic connectors. The repo needs no secrets.
- **Public repos show their runs.** On a public repo, anyone can see the Actions runs, including
  the program and puzzle input sent to each one. Puzzle inputs are never committed to the repo.
- **Inputs must fit in a dispatch.** GitHub limits the data sent to a run to about 58 KB of program
  plus input. AoC inputs are usually under 30 KB.

## Being a good AoC citizen

The AoC creator asks people not to use AI to solve the puzzles. Treat this as a demo of automation
and observability, and keep it off leaderboards whose owners haven't agreed to it.

The workflows follow AoC's automation guidelines:
- Each input is downloaded once.
- There is one calendar request per scheduled run, and nothing outside December.
- AoC's cooldowns are honored, and a rejected answer is never resubmitted.
- Requests carry the User-Agent you set in `AOC_USER_AGENT`.
