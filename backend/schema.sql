CREATE SCHEMA IF NOT EXISTS instaflow;
REVOKE ALL ON SCHEMA instaflow FROM PUBLIC;

CREATE TABLE IF NOT EXISTS instaflow.sessions (
    id text PRIMARY KEY,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS instaflow.login_limit (
    slot bigint PRIMARY KEY,
    attempts integer NOT NULL
);
CREATE TABLE IF NOT EXISTS instaflow.oauth_states (
    id text PRIMARY KEY,
    session_id text NOT NULL REFERENCES instaflow.sessions(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS instaflow.accounts (
    id text PRIMARY KEY,
    username text NOT NULL,
    token bytea,
    expires_at timestamptz NOT NULL,
    refresh_at timestamptz NOT NULL,
    status text NOT NULL,
    next_send_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS instaflow.campaigns (
    account_id text NOT NULL REFERENCES instaflow.accounts(id),
    media_id text NOT NULL,
    name text NOT NULL,
    keywords text[] NOT NULL,
    message text NOT NULL,
    link text NOT NULL,
    disclosure text NOT NULL,
    active boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, media_id)
);
CREATE TABLE IF NOT EXISTS instaflow.events (
    account_id text NOT NULL REFERENCES instaflow.accounts(id),
    comment_id text NOT NULL,
    media_id text NOT NULL,
    comment_text text,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    available_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'queued',
    attempts integer NOT NULL DEFAULT 0,
    message_id text,
    detail text,
    PRIMARY KEY (account_id, comment_id)
);
CREATE INDEX IF NOT EXISTS events_available ON instaflow.events (available_at) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS events_sending ON instaflow.events (account_id) WHERE status = 'sending';
CREATE INDEX IF NOT EXISTS events_recent ON instaflow.events (received_at DESC);

ALTER TABLE instaflow.accounts ADD COLUMN IF NOT EXISTS client_business_id text;
