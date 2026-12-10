# GVK InstaFlow implementation plan

The original repository at `8f1822d` provides FastAPI routing, a comment-ID private reply payload, a Next.js dashboard shell, and Railway build scaffolding. Its single Facebook Graph token, JSON fallback rules, synchronous webhook sends, and open test endpoints need replacement.

1. Keep the FastAPI and Next.js entry points. Export the dashboard for static hosting and scope admin API access to a configured HTTPS origin.
2. Use PostgreSQL for admin sessions, one-time OAuth state, accounts, campaigns and a durable comment queue. Encrypt tokens with a server-side key. Connect each Instagram professional account to one Instagram Login app.
3. Validate webhook HMACs before enqueueing. Match an explicit keyword on a configured reel and process one private reply per comment, with an affiliate disclosure. Persist rate limits and retries. Quarantine requests with an uncertain outcome.
4. Add the account, campaign, delivery and analytics views. Test the OAuth flow, webhook handling and persistent processing using PostgreSQL with simulated Meta responses.
5. Publish the verified branch and configure Railway, Supabase and Meta with authenticated access. Verify the public health endpoint and run a controlled private-reply smoke test.
