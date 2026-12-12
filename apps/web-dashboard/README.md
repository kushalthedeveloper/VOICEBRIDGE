# VOICEBRIDGE Web Dashboard

A React + TypeScript dashboard for the school workflow API.

## Run locally

Terminal 1 — API (from repository root):

```bash
python -m pip install -e ".[dev]"
uvicorn voicebridge.main:app --reload
```

Terminal 2 — dashboard:

```bash
cd apps/web-dashboard
npm install
npm run dev
```

Open http://127.0.0.1:5173.

Set `VITE_API_URL` if the API is hosted somewhere other than http://127.0.0.1:8000.

The identity selector sends development-only actor headers. It is intentionally not presented as secure login. Do not expose this dashboard/API to a public network or use real school data until OIDC authentication and authorization are implemented.
