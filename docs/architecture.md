# Architecture

```text
Browser → FastAPI → workspace-scoped records and durable Run / QueueJob
                                      ↓
                              independent Worker
                                      ↓
                  Coordinator → persistent task dependency graph
                                      ↓
                    Research → Selection → Application
```

Writing is independently triggered and shares RuntimeHarness. Ordinary Advisor
chat has a separate workflow and does not automatically invoke the professional DAG.

Business code loads a SKILL.md, constructs TaskSpec and registers handlers.
RuntimeHarness validates actions, applies allowlists/budgets, records Trace events
and invokes checkpoint callbacks. Python validators decide completion; model finish
does not establish success by itself.

Research first reads the supplied official page, extracts supported requirements
and checks missing material topics. A bounded decision can choose a relevant
unread discovered link. Page attempts, steps, time and model calls are limited.

Identity storage, per-workspace business databases and public catalog storage have
separate roles. The public release contains none of the runtime databases or uploads.
Workers claim expiring tokens and renew leases. A before_commit check verifies the
token, leased status and expiry inside each fenced business transaction.

Research artifacts and their checkpoint result commit together; WorkflowRun's final
status is committed afterward. Selection, Application and current Writing tasks
share specialist.py, with transactional receipts. Recovery reuses committed results;
external model calls and billing are not guaranteed to occur exactly once.

Current structured records take priority over historical summaries. Context is scoped
by program, application and document. There is no delivered vector-database pipeline.
One MCP Server exposes read_official_page over stdio. Extraction stays in the backend.
Sources, contiguous quotes, numbers and selected subject/cycle/policy bindings are
checked; these checks do not constitute general semantic entailment.

site/ is an independent static demo. Fictional records stay in browser localStorage.
It has no Python service, model credentials, real network research or private uploads.
