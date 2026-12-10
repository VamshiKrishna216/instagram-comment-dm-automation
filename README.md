# GVK InstaFlow

Self-hosted Instagram comment-to-DM automation for multiple business and creator accounts using one Meta app. The single-admin dashboard manages accounts, reel campaigns, delivery logs, and 30-day activity. FastAPI uses Supabase PostgreSQL for durable processing and serves the exported Next.js dashboard in the Railway image.

## How replies are sent

Invite people to request the link by commenting a clearly advertised keyword on the reel. A campaign starts paused. When active, it matches whole words or phrases on that account and reel, using case-insensitive Unicode normalization. The reply includes your message, affiliate disclosure, and HTTPS link. Only Meta-signed comment notifications are eligible. Meta allows one private reply per comment within seven days. Live comments and follow-ups are outside this workflow. See [Meta private replies](https://developers.facebook.com/documentation/instagram-platform/private-replies).

PostgreSQL deduplicates account and comment IDs and records every outcome. A single worker uses a durable per-account send interval, honors Meta rate-limit errors, and retries explicit throttling or connection-establishment timeouts up to five attempts. A timeout after a possible send, a Meta server failure, or an interrupted in-flight job is recorded as **uncertain** and stays out of automatic retry. A completed event drops the comment text. Delivery outcomes are retained for 90 days, and the DM logs show the latest 100 events.

## Deploy on Railway

1. Create or select a Supabase project. Copy the PostgreSQL **Session pooler** DSN for IPv4 from **Connect**, URL-encode special characters in the password, and require TLS using `sslmode=require` or certificate verification with a trusted CA. The backend initializes the `instaflow` schema on startup. The connecting role needs schema creation rights on the database for initial setup. Keep `instaflow` outside Supabase Data API exposed schemas. [Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. Install the [Railway CLI](https://docs.railway.com/cli) with `npm install -g @railway/cli` if it is unavailable. Run `railway login` and confirm `railway whoami`. In Railway, connect the GitHub repository and select the branch containing this implementation. Keep the service root at the repository root and config path at `/railway.json`. Railway builds `backend/Dockerfile` and deploys new pushes on the linked branch. Enable **Wait for CI** if you want builds gated on the included checks. Run `railway link` in the checkout to select this project, environment, and service for future CLI operations. [Railway autodeploys](https://docs.railway.com/deployments/github-autodeploys)
3. Generate a public domain in the Railway service's **Networking** settings or use `railway domain` after linking. Set the variables below in the Railway service's **Variables** UI. Deploy after all variables are populated. Fetch `https://<domain>/health` and check for HTTP 200 with `{"status":"healthy"}`. Open `https://<domain>/` to sign in.
4. In one Meta app, configure **Instagram API with Instagram Login**. Set the exact OAuth redirect URL to `https://<domain>/oauth/instagram/callback`. Set the Instagram webhook callback to `https://<domain>/webhook`, supply the matching verification token, and subscribe to `comments`. Use authorized app roles/testers to validate development access. Meta lists Live mode and Advanced Access for comment notifications and business verification for production access. Complete the relevant Meta review, privacy and data deletion settings. [Meta webhook setup](https://developers.facebook.com/documentation/instagram-platform/webhooks/setup)
5. In GVK InstaFlow, connect each professional account. Each connection exchanges and encrypts its own token and subscribes that account to comments. Create a paused campaign for an owned reel, confirm the keyword, link, and disclosure, and activate it. Have a consenting secondary account comment the advertised keyword on that reel. Confirm one DM and one sent log entry. Check a second professional account and a nonmatching comment before expanding use.

### Railway variables

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Supabase PostgreSQL Session pooler DSN with TLS |
| `PUBLIC_BASE_URL` | Backend HTTPS origin with no path |
| `DASHBOARD_ORIGIN` | Dashboard HTTPS origin. Use the backend origin for the bundled dashboard |
| `ADMIN_PASSWORD_HASH` | Run `python backend/hash_password.py` and paste the resulting hash |
| `INSTAGRAM_APP_ID` | Instagram App ID from Instagram Login setup |
| `INSTAGRAM_APP_SECRET` | Instagram App Secret for OAuth exchange |
| `META_WEBHOOK_APP_SECRET` | Signing secret for the Meta app that delivers webhook notifications |
| `WEBHOOK_VERIFY_TOKEN` | Random verification string shared by Railway and Meta |
| `GRAPH_API_VERSION` | A Graph API version supported by your Meta app, for example `v27.0` where supported |
| `TOKEN_KEYS` | Fernet key generated with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |

Generate the verify token with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Keep secrets in the service configuration and keep a secure backup of the encryption keys. To introduce a new key, put it first in the comma-separated list and keep old keys until all stored tokens have refreshed or the accounts have reconnected. Disable request query logging at any additional reverse proxy. Use one strong admin password. To invalidate all existing admin sessions after changing it, clear `instaflow.sessions` using the database console.

### Resource usage

The deployment uses one Uvicorn process with one worker thread, up to four PostgreSQL connections, a static dashboard and indexed PostgreSQL jobs. It needs outbound internet access to Supabase and Meta. Railway's Free plan includes $1/month of resource usage. Measure actual usage after deploying. The worker periodically checks the queue and refreshes tokens, so it can keep Railway awake. A service that stops due to a usage limit cannot process queued replies or refresh tokens until it runs again. [Railway Free plan](https://docs.railway.com/pricing/free-plan) · [Railway Serverless behavior](https://docs.railway.com/deployments/serverless)

## Static dashboard on your existing hosting

Set `NEXT_PUBLIC_API_URL` to the public backend URL before running `npm ci` and `npm run build` in `frontend/`. Upload `frontend/out/` to the site's root. This build variable is public and contains the URL only. Set `DASHBOARD_ORIGIN` to the frontend origin. Use HTTPS origins on the same site, for example `https://dashboard.example.com` and `https://api.example.com`, so browsers send the host-only session cookie on dashboard API requests. The bundled Railway dashboard works on the Railway domain itself when both origins point there.

## Local development and tests

Use Python 3.11, Node.js 22 and local PostgreSQL. In `backend/`, copy `.env.example` to `.env`, supply local values, set `LOCAL_DEVELOPMENT=1` and use loopback origins such as `http://localhost:8000` and `http://localhost:3000`. Start the backend with `uvicorn main:create_app --factory --port 8000 --no-access-log`. In `frontend/`, put `NEXT_PUBLIC_API_URL=http://localhost:8000` in `.env.local`, then run `npm ci` and `npm run dev`. Live OAuth and webhooks require the public HTTPS setup.

Install backend test dependencies with `python -m pip install -r requirements.txt pytest httpx`. Set `INSTAFLOW_TEST_DSN` to a **disposable** PostgreSQL database and run `python -m pytest -q` in `backend/`. The tests drop and recreate the application's test schema and simulate Meta. Run `npm ci && npm run build` in `frontend/` for the dashboard build and TypeScript checks.

Existing JSON reel rules can be recreated as paused database campaigns after connecting the corresponding account. The original global default and public-reply action have been retired.
