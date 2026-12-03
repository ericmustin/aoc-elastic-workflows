# Image the generated programs run in (see job.py). Built by .github/workflows/sandbox-image.yml.
# Libraries the solver agent is told it may use; keep in sync with elastic/agents/aoc-solver.json.
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.2.* networkx==3.4.* sympy==1.13.* z3-solver==4.13.*
ENV PYTHONUNBUFFERED=1
WORKDIR /tmp
