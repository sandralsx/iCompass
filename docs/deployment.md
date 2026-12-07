# Deploy the original full application

The root Dockerfile builds the original Next.js frontend and runs FastAPI, the
independent queue Worker, MCP stdio subprocesses and Nginx. Chromium is installed
for the existing portal assistant. There is no separate static demonstration.

## Tencent Cloud Lighthouse or CVM

Use an existing Linux server with Docker. Keep the application's container data
on the server's persistent disk: mount a dedicated /srv/icompass/data directory
at /data, or use the named Docker volume in the example below. Install the HTTPS
reverse proxy alongside the application and route the domain to port 8080 on
loopback. Keep API port 8400 and Next.js port 3000 internal to the container.

Tencent Cloud documents [Docker environments](https://cloud.tencent.com/document/product/1207/60423)
and [persistent container directory mounts](https://cloud.tencent.com/document/product/1207/60329).
The server, region, existing workloads and domain must be identified before
applying changes. A CloudBase/serverless deployment requires separate verification
of persistent filesystem support; the current application requires SQLite files
and a continuously running Worker.

Store DEEPSEEK_API_KEY in a root-readable runtime environment file on the server,
outside the Git checkout. Pass it with Docker's --env-file option. Use one running
application container, set a restart policy and allow 30 seconds for shutdown.
Retain the existing model adapter and select a model available to the account.

## Other container hosts (Railway example)

1. Create a service from this repository, with the repository root as its build
   context. Railway detects the root Dockerfile. Keep the image's default command.
2. Attach a persistent volume at **/data** before starting. Use **one replica**.
   The bootstrap database, identity database, workspace databases, catalog and
   uploaded files all live under this mount. Do not replace SQLite with PostgreSQL.
3. Set **DEEPSEEK_API_KEY** in the service's runtime secrets. Set DEEPSEEK_MODEL
   to a compatible model enabled for your account (default: deepseek-flash).
   Do not add the key as a Docker build argument or a NEXT_PUBLIC_ variable.
4. Generate an HTTPS domain, route it to the injected PORT, set the deployment
   healthcheck to **/healthz**, and allow 120 seconds for startup. Enable restart
   on failure and allow 30 seconds for graceful shutdown.
5. Open the original homepage, register a fresh account and run a real research
   task. Check its evidence, completion status and Worker logs, then restart and
   verify the saved workspace remains available. Only this live test establishes
   that the selected model account and deployed networking work together.

Railway's [Dockerfile](https://docs.railway.com/builds/dockerfiles),
[volume](https://docs.railway.com/volumes) and
[healthcheck](https://docs.railway.com/deployments/healthchecks) documentation
describe these platform settings. Select and approve any paid hosting plan in
your own account. Hosting and model use have separate billing.

The application starts with a new cloud database. Local personal workspaces,
uploads and credentials are excluded from both Git and the Docker build context.
Back up the entire /data volume using the hosting provider's backup facilities.
Do not enable replicas or attach the same SQLite files to multiple machines.

## Any Docker server

```bash
docker build -t icompass .
docker volume create icompass-data
# Set DEEPSEEK_API_KEY securely in your shell/session before this command.
docker run -d --name icompass --restart unless-stopped \
  --stop-timeout 30 -p 127.0.0.1:8080:8080 \
  -v icompass-data:/data -e DEEPSEEK_API_KEY icompass
```

Put an HTTPS reverse proxy in front of port 8080 and preserve the public Host and
X-Forwarded-Proto headers. For HTTP-only local container testing, set
COOKIE_SECURE=0 explicitly. Production defaults to Secure session cookies.

Nginx routes /api/ directly to FastAPI while preserving Host for the existing CSRF
validation; other pages go to the original Next.js server. Proxy timeouts are 480
seconds. The process supervisor stops the container if any required process exits;
the hosting platform restarts it. Queue recovery still uses the existing leases,
checkpoints and transactional receipts. Provider request limits may impose an
additional timeout, so verify long AI operations on the chosen host.

Local preparation checks on 2026-12-07 passed: frontend production build,
typecheck, five existing frontend regression groups, ten identity/readiness tests,
Python lint/format and the public-source privacy scan. No live model was called.
These checks do not substitute for the Linux container workflow or cloud checks.

The Linux image build and all container smoke checks passed in
[GitHub Actions](https://github.com/sandralsx/iCompass/actions/runs/47754826460)
on 2026-12-07. Cloud deployment and live model validation remain pending.

The Production container workflow builds the Linux image and checks homepage
delivery, secure cookies, same-origin CSRF validation, persistence across restart
and fail-fast behavior after killing the Worker. It uses a synthetic credential
and makes no model calls. Cloud deployment and live model validation are separate.
