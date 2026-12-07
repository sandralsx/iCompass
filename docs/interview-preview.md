# Original application: temporary interview preview

**[Open iCompass](https://boxed-competitive-sweet-deliver.trycloudflare.com)**

The original Next.js interface, Python backend, independent queue Worker and real
DeepSeek integration run on the host computer. Cloudflare forwards HTTPS requests
to the local gateway. This is the full original application with a separate
preview database. There is no replacement interface or simulated AI response.

The host computer must remain awake, online and running the preview processes.
Stopping the tunnel makes the URL unavailable; restarting creates a different
URL. Update this document, README and the GitHub repository homepage when the
address changes. A fresh address can take a short time to resolve in DNS.
See [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).

## Start

Install the backend dependencies and frontend dependencies using the main README,
then build the frontend with `npm run build` in frontend/. Install the official
cloudflared executable from [Cloudflare](https://developers.cloudflare.com/tunnel/downloads/).
Activate the backend virtual environment and run from the repository root:

```bash
python scripts/share_local.py --node /path/to/node \
  --cloudflared /path/to/cloudflared --env-file /private/path/backend.env
```

On Windows use the equivalent .exe paths. Node.js 22+ is required. Keep this process
running during the interview; Ctrl+C stops the preview. The environment file
supplies only DEEPSEEK_API_KEY and optional DEEPSEEK_MODEL. Its database settings
are ignored: the preview always uses its own .tmp/live-preview/data directory.
The model key stays in the local backend and Worker environment. It is excluded
from frontend, gateway, tunnel and state files.

Ports default to API 8401, frontend 3401 and gateway 3402, all bound to loopback.
The existing private local instance on 3400/8400 is independent. Files, accounts
and records created in this preview persist locally between preview restarts.
Visitors can use guest mode or register an account in the original interface;
some original AI features require login. Real model calls consume the host's
DeepSeek credits. Use synthetic applicant data when demonstrating the product.

## Stop

```bash
python scripts/share_local.py --stop
```

The supervisor shuts down its own preview processes. It does not stop the private
application or delete the preview database. Runtime state and logs are ignored by
Git. The current link is recorded locally in .tmp/live-preview/state.json.

## Verified on 2026-12-07

- Original homepage and background form opened through the public HTTPS URL.
- Background save/reload worked in Chrome; synthetic form values were cleared.
- Secure/HttpOnly cookies and same-origin CSRF validation passed.
- A real DeepSeek advisor request reached succeeded through the independent Worker.
- Another visitor could not access the verification conversation.
- Three gateway tests covered routing, original Host, query/body forwarding and cookies.

The real AI check establishes one successful advisor request. It does not establish
all research/writing workflows, model quality, production capacity or availability.
