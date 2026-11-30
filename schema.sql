-- Refer & Earn Telegram Bot — PostgreSQL Schema (Supabase-ready)

CREATE TABLE IF NOT EXISTS users (
    user_id               BIGINT PRIMARY KEY,
    username              TEXT,
    full_name             TEXT,
    balance               NUMERIC(12, 4) NOT NULL DEFAULT 0,
    total_earned          NUMERIC(12, 4) NOT NULL DEFAULT 0,
    wallet_bep20          TEXT,
    referrer_id           BIGINT,
    referral_credited     BOOLEAN NOT NULL DEFAULT FALSE,
    force_join_passed     BOOLEAN NOT NULL DEFAULT FALSE,
    tasks_completed_count INT NOT NULL DEFAULT 0,
    warnings_count        INT NOT NULL DEFAULT 0,
    is_banned             BOOLEAN NOT NULL DEFAULT FALSE,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_users_referrer_id ON users (referrer_id);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Seed default settings
INSERT INTO settings (key, value) VALUES
    ('ref_reward', '0.05'),
    ('ref_condition', 'BOTH'),
    ('min_withdraw', '1.00'),
    ('payout_channel_id', ''),
    ('max_warnings_ban', '3')
ON CONFLICT (key) DO NOTHING;

CREATE TABLE IF NOT EXISTS force_channels (
    id          SERIAL PRIMARY KEY,
    chat_id     TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    invite_link TEXT NOT NULL,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_force_channels_active ON force_channels (is_active);

CREATE TABLE IF NOT EXISTS tasks (
    id            SERIAL PRIMARY KEY,
    chat_id       TEXT NOT NULL,
    title         TEXT NOT NULL,
    invite_link   TEXT NOT NULL,
    reward        NUMERIC(12, 4) NOT NULL,
    stay_hours    INT NOT NULL DEFAULT 24,
    max_users     INT NOT NULL DEFAULT 0,
    current_users INT NOT NULL DEFAULT 0,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tasks_active ON tasks (is_active);

CREATE TABLE IF NOT EXISTS user_tasks (
    id          SERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    task_id     INT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    reward_paid NUMERIC(12, 4) NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'monitoring'
                CHECK (status IN ('monitoring', 'completed_safe', 'penalized')),
    joined_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at  TIMESTAMPTZ NOT NULL,
    UNIQUE (user_id, task_id)
);

CREATE INDEX IF NOT EXISTS idx_user_tasks_status_expires ON user_tasks (status, expires_at);

CREATE TABLE IF NOT EXISTS withdrawals (
    id           SERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    amount       NUMERIC(12, 4) NOT NULL,
    wallet_bep20 TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'rejected')),
    tx_hash      TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_withdrawals_user_status ON withdrawals (user_id, status);

-- ------------------------------------------------------------------
-- Phase 4 Migration: Mini App 1-Tap IP Verification
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS ip_address TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS ip_verified BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS ip_is_duplicate BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_blocked_reason TEXT DEFAULT NULL;

CREATE INDEX IF NOT EXISTS idx_users_ip_address ON users (ip_address);

INSERT INTO settings (key, value) VALUES
    ('ip_verify_enabled', 'true')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase 5 Migration: Task Channel & Live Payout Channel
-- ------------------------------------------------------------------
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS channel_message_id BIGINT;

INSERT INTO settings (key, value) VALUES
    ('task_channel', ''),
    ('task_channel_enabled', 'true'),
    ('payout_channel_enabled', 'true')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase X-1 Migration: X (Twitter) Account Linking & Task Columns
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_x_accounts (
    user_id            BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    x_user_id          TEXT UNIQUE NOT NULL,
    x_username         TEXT NOT NULL,
    display_name       TEXT,
    followers_count    INT NOT NULL DEFAULT 0,
    following_count    INT NOT NULL DEFAULT 0,
    account_created_at TIMESTAMPTZ,
    verified_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_synced_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_user_x_accounts_username ON user_x_accounts (LOWER(x_username));

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS platform TEXT DEFAULT 'telegram';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS task_type TEXT DEFAULT 'tg_join';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_x_handle TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tweet_id TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS min_followers INT DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS min_account_age_days INT DEFAULT 0;

INSERT INTO settings (key, value) VALUES
    ('x_tasks_enabled', 'true'),
    ('x_sync_interval_days', '7')
ON CONFLICT (key) DO NOTHING;

