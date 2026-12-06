# iCompass

### A Multi-Agent Platform for Graduate Applications

Manage applicant background, official program evidence, school comparison,
application progress and writing suggestions in one workspace. Built with
Next.js / React / TypeScript, FastAPI / Pydantic, SQLAlchemy / SQLite and a
custom Python Agent Runtime Harness.

**[Live interactive demo](https://icompass-public-demo.tomato-star.chatgpt.site)** ·
**[Source](https://github.com/sandralsx/iCompass)** · [Architecture](docs/architecture.md)
· [Testing](docs/testing.md) · [Demo source](site/) · [Attribution](docs/attribution.md)

## Explore the project

| Mode | Behavior | Storage |
| --- | --- | --- |
| Public interactive demo | Edit a fictional profile, inspect preset evidence, compare programs, track materials and edit a sample draft. Research/writing are explicitly simulated; no login or API key. | Visitor's browser only, with a reset control. |
| Full local application | Original frontend, Python API, independent Worker, MCP official-page reader and configured model adapter. | Fresh local SQLite workspaces and upload directories. |

The independent demo in site/ does not host Python, call a live model, fetch school
pages or process uploads. The full implementation and isolated tests are included.

## Implemented capabilities

- **Execution:** TaskSpec, tool allowlists, Pydantic contracts, budgets, structured
  traces and checkpoints shared across professional roles.
- **Coordination:** deterministic Coordinator and persistent task DAG for
  Research → Selection → Application; Writing is independently triggered.
- **Recovery:** SQLite queue, leases, heartbeats, commit-time ownership checks and
  transactional receipts for supported tasks. External model calls are not exactly-once.
- **Context/evidence:** scoped current records, recent messages, quotation-backed
  summaries and fallback excerpts; MCP stdio retrieval with source/quote/binding checks.
- **Business Skills:** four SKILL.md files. Python enforces permissions and completion.
- **Workspace:** profile review, candidates, materials, recommender drafts,
  writing suggestions, explicit acceptance, revision history and DOCX export.

## Run the full application

Prerequisites: **Python 3.12+**, **Node.js 22+**, npm and Git. Identity and workspace
isolation currently require SQLite; PostgreSQL is not a drop-in replacement.

```bash
git clone https://github.com/sandralsx/iCompass.git
cd iCompass
python -m venv backend/.venv
```

Windows PowerShell:

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock
Copy-Item backend/.env.example backend/.env
Copy-Item frontend/.env.example frontend/.env.local
npm --prefix frontend ci
```

macOS/Linux:

```bash
backend/.venv/bin/python -m pip install -r backend/requirements.lock
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env.local
npm --prefix frontend ci
```

Set `DEEPSEEK_API_KEY` in **backend/.env** for real model features. An empty key
leaves those features unavailable rather than substituting fake answers. The
adapter defaults to `deepseek-flash`; change `DEEPSEEK_MODEL` for a compatible
model available to your account. Never expose credentials to the frontend.

```bash
python dev.py
```

The launcher starts the frontend at **http://127.0.0.1:3400**, API documentation at
**http://127.0.0.1:8400/docs**, and an independent Worker. Ctrl+C stops these processes.
For the optional local browser assistant, use the virtualenv's Python to run
`python -m playwright install chromium`. It does not automatically submit applications,
pay fees or send emails.

Databases are created locally on first run. No personal workspace, upload or upstream
rankings database is distributed. Supply optional rankings locally using QS_RANKINGS_DB.

## Repository map

```text
backend/app/agent_runtime/     Harness, contracts, traces and checkpoints
backend/app/agents/            Research, planning specialists and Coordinator
backend/app/business_skills/   Four SKILL.md files
backend/app/research_mcp/      Official-page MCP client/server
backend/app/task_queue.py      Durable leases, heartbeats and fencing
backend/app/queue_worker.py    Independent Worker
backend/tests/                Isolated tests and synthetic fixtures
frontend/                     Original Next.js application
scripts/                      Offline evaluation and recovery replay
site/                         Browser-local demonstration
docs/                         Public architecture and verification
licenses/                     Upstream software and font licenses
```

## Verification and known limits

See [docs/testing.md](docs/testing.md) for offline checks and [release verification](docs/release-verification.md) for this public copy. Synthetic tests do not
measure real model quality, admission outcomes or production throughput.
Exact quotes do not establish general semantic correctness: selected explicit
bindings are checked, with known optional/required and cross-task cache limitations.
Extracted requirements require human review before deterministic eligibility use.
Writing suggestions update the body only after acceptance.

MIT for project code; retained third-party licenses apply to their components.
See [LICENSE](LICENSE), [NOTICE](licenses/NOTICE.md) and [attribution](docs/attribution.md).
