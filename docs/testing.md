# Offline verification

Activate backend/.venv, then run from the repository root:

```bash
python -m pip install -r backend/requirements-dev.txt
python -m ruff check backend scripts dev.py
python -m ruff format --check backend scripts dev.py
python scripts/verify_agent_harness.py --report artifacts/agent-quality.json
python scripts/evaluate_agent_outputs.py --report artifacts/grounding-eval.json
python scripts/replay_agents.py
python scripts/replay_recovery.py --transport mcp
```

The engineering runner uses temporary bootstrap/workspace databases, mock models
and synthetic official pages. docs/evals tests acceptance/rejection contracts,
not live model accuracy. Historical local reports are not copied into this release.

For the complete backend suite, run pytest from backend/ with a new temporary
DATABASE_URL, QS_RANKINGS_DB pointing to an absent temporary file, DEEPSEEK_API_KEY
empty, CATALOG_AUTO_REFRESH=0, ICOMPASS_RESEARCH_ENGINE=legacy,
ICOMPASS_RESEARCH_TRANSPORT=local and ICOMPASS_EXECUTION_MODE=inline.
Never run against personal workspaces.

Frontend: run npm ci, npm run typecheck and npm run build inside frontend/.

Container: `docker build -t icompass:smoke .` then
`python scripts/smoke_container.py`. This requires Docker on Linux and uses only
synthetic data, a synthetic credential and a disposable named volume. See
[deployment](deployment.md) for the separate live model validation.
