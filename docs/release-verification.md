# Public release verification — 2026-12-06

- Source-only copy: no real .env, databases, uploads, private handoffs, resumes, logs or backups.
- Original copied source fingerprints remained unchanged in the maintenance directory.
- Agent engineering harness: **251 passed / 251 total**, synthetic fixtures, no model API calls.
- Grounding contracts: **18 matched / 18 cases**; not model accuracy.
- Agent crash/recovery replay: six boundaries passed.
- MCP stdio crash/recovery replay: nine baseline/crash boundaries passed.
- Python lint and formatting, frontend typecheck and production build passed.
- Five existing frontend regression groups passed: resume import, navigation, auth policy,
  program comparison/chat keyboard and application progress/workspace sync.

The separate static demonstration and its checks have been removed from this release.
Production container checks run separately in the Production container workflow.
Cloud publication and real model validation are pending hosting account access;
the earlier local checks above do not establish those results.

## Release-only adjustments

The source copy keeps the original backend and frontend business implementation.
Public README, launch/config templates, attribution and this verification summary are new.
TypeScript generated paths were cleaned. CI uses SQLite rather than the obsolete PostgreSQL job.
Next.js was patched from 16.4.2 to **16.4.6**, with a matching lockfile and official registry URLs.
See the [official November security release](https://nextjs.org/blog/november-2026-security-release).

The first frontend build used a temporary dependency junction and failed workspace-root
resolution. A standalone patched dependency installation subsequently built successfully.
The original maintenance copy and its installed packages were not upgraded.
Historical failed attempts remain in ignored local logs; successful final checks are summarized
in release-verification.json. GitHub Actions results, when available, are separate from these
local results. This does not establish production throughput, full accessibility certification
or real model correctness.
