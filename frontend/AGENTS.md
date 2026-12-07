<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

## Maintenance copy constraints

Preserve all UI source, styling, assets, routes, API payloads and interactions.
Do not redesign or rename components as part of backend code cleanup. Keep the
generated Next.js rules above. Read locally bundled Next.js documentation before
editing frontend code. The build may update generated `next-env.d.ts` and add its
output directory to `tsconfig.json`; do not remove existing entries.

For local development alongside another copy use `NEXT_DIST_DIR=.next-clean` and
`API_INTERNAL_URL=http://127.0.0.1:8400`. The isolated Docker build uses `.next`
and standalone output. Production build output must not overlap another running
copy. Existing scripts are `typecheck`, `build`, `dev`, `start`;
there is no `lint` script. Dependencies and lockfile must stay synchronized.
