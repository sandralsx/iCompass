# Backend conventions

- Use the existing FastAPI/Pydantic/SQLAlchemy patterns and synchronous/asynchronous
  boundaries. This maintenance task does not introduce services, frameworks or migrations.
- Ruff owns Python formatting and the configured correctness checks. Follow the
  project's Python 3.12-compatible syntax; the Windows environment uses Python 3.13.
- Import side effects that register ORM tables or runtime handlers are intentional:
  retain them with a narrow `# noqa: F401` comment explaining the registration.
- Re-exported test fixtures and API symbols must remain available. Prefer explicit
  same-name aliases to make intentional exports visible to static analysis.
- Do not move calls out of transactions, alter commit order, or change lease,
  cancellation, retry and checkpoint behavior while removing unused local bindings.
- Prompt literals, SQL, regular expressions, evidence text and business Skill files
  are behavioral inputs. Preserve their values when formatting code.
- Keep developer-only tools out of the runtime dependency lock.
