# GVK InstaFlow

Self-hosted Instagram comment-to-DM automation for multiple business and creator accounts using one Meta app. The single-admin dashboard manages accounts, reel campaigns, delivery logs, and 30-day activity. FastAPI uses Supabase PostgreSQL for durable processing and serves the exported Next.js dashboard as Cloudflare Workers Static Assets.

## How replies are sent

Invite people to request the link by commenting a clearly advertised keyword on the reel. A campaign starts paused. When active, it matches whole words or phrases on that account and reel, using case-insensitive Unicode normalization. The reply includes your message, affiliate disclosure, and HTTPS link. Only Meta-signed comment notifications are eligible. Meta allows one private reply per comment within seven days. Live comments and follow-ups are outside this workflow. See [Meta private replies](https://developers.facebook.com/documentation/instagram-platform/private-replies).

PostgreSQL deduplicates account and comment IDs and records every outcome. A single worker uses a durable per-account send interval, honors Meta rate-limit errors, and retries explicit throttling or connection-establishment timeouts up to five attempts. A timeout after a possible send, a Meta server failure, or an interrupted in-flight job is recorded as **uncertain** and stays out of automatic retry. A completed event drops the comment text. Delivery outcomes are retained for 90 days, and the DM logs show the latest 100 events.

## Deploy on Cloudflare Workers Free

1. Create a dedicated Supabase Free project and run `backend/schema.sql` in its SQL Editor. Keep the `instaflow` schema outside Supabase Data API exposed schemas. A dedicated Postgres login with `USAGE` on that schema and only `SELECT, INSERT, UPDATE, DELETE` on its tables is sufficient at runtime. [Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. In Cloudflare, create a Hyperdrive configuration for the Supabase primary PostgreSQL endpoint. Use the dedicated database login and disable query caching for fresh session and queue reads. Enter the Hyperdrive ID in the `[[hyperdrive]]` block in `wrangler.toml`. Keep the database credential in Hyperdrive's origin settings and require TLS on the origin connection. [Supabase Hyperdrive guide](https://developers.cloudflare.com/hyperdrive/examples/connect-to-postgres/postgres-database-providers/supabase/)
3. Build the dashboard with `npm ci --prefix frontend` and `npm run frontend:build`. With Node.js, uv, and Wrangler available, sign in to Wrangler. Run `uv run pywrangler deploy --dry-run` from the repository root, then deploy with `uv run pywrangler deploy`. Add the variables below to the Cloudflare Worker. Check `/health` on its workers.dev URL for HTTP 200 and `{"status":"healthy"}`.
4. For automatic deployments, connect the GitHub branch in Worker **Settings > Builds**. Use the repository root, build command `npm ci --prefix frontend && npm run frontend:build`, and deploy command `uv run pywrangler deploy`. Install uv in the build command if the environment does not already include it. Keep the Cloudflare Worker name identical to the name in Wrangler config. [Cloudflare Git integration](https://developers.cloudflare.com/workers/ci-cd/builds/git-integration/)
5. In one Meta app, configure **Instagram API with Instagram Login**. Register the exact backend HTTPS OAuth redirect URL ending in `/oauth/instagram/callback`, then register `/webhook` with the configured verification token and subscribe to `comments`. Meta lists Live mode and Advanced Access for comment notifications and business verification for production access. Complete the applicable review, privacy and data deletion settings. [Meta webhook setup](https://developers.facebook.com/documentation/instagram-platform/webhooks/setup)
6. Sign in to the dashboard and connect each professional account. Create a paused campaign for an owned reel, confirm the keyword, link and disclosure, and activate it. Have a consenting secondary account comment the advertised keyword. Confirm exactly one private reply and a matching sent log entry. Repeat against a second connected professional account.

The dashboard and database health endpoint can run before Meta credentials are configured. Instagram account connection stays unavailable until all four Meta credential and webhook variables are set.

### Cloudflare Worker variables

| Variable | Value |
| --- | --- |
| `PUBLIC_BASE_URL` | The Worker HTTPS origin with no path |
| `DASHBOARD_ORIGIN` | Optional same-origin override. Leave unset for bundled assets |
| `ADMIN_PASSWORD_HASH` | Secret. Run `python backend/hash_password.py --worker` and save the generated random admin password privately |
| `INSTAGRAM_APP_ID` | Instagram App ID from Instagram Login setup |
| `INSTAGRAM_APP_SECRET` | Secret. Instagram App Secret for OAuth exchange |
| `META_WEBHOOK_APP_SECRET` | Secret. Signing secret for webhook notifications |
| `WEBHOOK_VERIFY_TOKEN` | Secret. Random string configured in both Cloudflare and Meta |
| `GRAPH_API_VERSION` | A Graph API version supported by the Meta app |
| `TOKEN_KEYS` | Secret. One or more comma-separated URL-safe Base64 256-bit keys, newest first |

Generate each token key with `python -c "import secrets; print(secrets.token_urlsafe(32) + '=')"`. Generate the webhook verification token with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Keep old token keys until all existing accounts have refreshed or reconnected. Accounts connected on a legacy Fernet installation must reconnect on Workers. Change the admin password by generating a fresh password and hash, then clear `instaflow.sessions` in the database if you need to revoke existing sessions. Avoid logging request URLs because OAuth callback URLs contain short-lived codes.

### Free plan behavior

Webhooks enqueue comments in PostgreSQL before acknowledging Meta. The one-minute Cron processes up to three queued events per invocation. A separate ten-minute Cron handles token maintenance and interrupted jobs. Static asset requests bypass Python. Cloudflare Free limits Cron CPU to 10 ms per invocation and Hyperdrive to 100,000 queries per day. Check actual CPU and backlog on the deployed Worker before increasing volume. [Workers limits](https://developers.cloudflare.com/workers/platform/limits/) · [Hyperdrive pricing](https://developers.cloudflare.com/hyperdrive/platform/pricing/)

## Static dashboard on your existing hosting

Set `NEXT_PUBLIC_API_URL` to the public backend URL before running `npm ci` and `npm run build` in `frontend/`. Upload `frontend/out/` to the site's root. This build variable is public and contains the URL only. Set `DASHBOARD_ORIGIN` to the frontend origin. Use HTTPS origins on the same site, for example `https://dashboard.example.com` and `https://api.example.com`, so browsers send the host-only session cookie on dashboard API requests. The bundled Cloudflare dashboard uses the Worker origin. The separate-host option applies to the local or container backend, which configures CORS for DASHBOARD_ORIGIN.

## Local development and tests

Use Python 3.11, Node.js 22 and local PostgreSQL. In `backend/`, copy `.env.example` to `.env`, supply local values, set `LOCAL_DEVELOPMENT=1` and use loopback origins such as `http://localhost:8000` and `http://localhost:3000`. Start the backend with `uvicorn main:create_app --factory --port 8000 --no-access-log`. In `frontend/`, put `NEXT_PUBLIC_API_URL=http://localhost:8000` in `.env.local`, then run `npm ci` and `npm run dev`. Live OAuth and webhooks require the public HTTPS setup.

Install backend test dependencies with `python -m pip install -r requirements.txt pytest 'psycopg[binary]'`. Set `INSTAFLOW_TEST_DSN` to a **disposable** PostgreSQL database and run `python -m pytest -q` in `backend/`. The tests drop and recreate the application's test schema and simulate Meta. Run `npm ci && npm run build` in `frontend/` for the dashboard build and TypeScript checks.

Existing JSON reel rules can be recreated as paused database campaigns after connecting the corresponding account. The original global default and public-reply action have been retired.

### Unified Login for a new Meta app

Link the Meta app to a business portfolio you administer and configure Facebook Login for Business with an Instagram Login Compatible configuration. Request the Instagram account asset and `instagram_basic`, `instagram_manage_comments`, and `instagram_manage_messages`. Pick a non-expiring system-user token for this deployment so periodic token refresh is unnecessary. Expiring Unified Login tokens require reconnection before expiry. Apply `backend/schema.sql` to Supabase again to add the business ID column, then deploy the Worker. Configure `META_APP_ID`, `META_LOGIN_CONFIG_ID`, and the secret `META_APP_SECRET` alongside the existing webhook verification token. Register the same callback and redirect paths above. The Worker exchanges the callback code, discovers the shared Instagram accounts, and subscribes each account to comments. Run one consented test and verify delivery in the receiving Instagram inbox and the dashboard.
