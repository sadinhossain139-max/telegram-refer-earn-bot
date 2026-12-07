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

-- ------------------------------------------------------------------
-- Phase R-1 Migration: Dual Referral, Lifetime Commission, Tiers, Quests & Leaderboard
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS adv_referral_qualified BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS commission_earned NUMERIC(12, 4) DEFAULT 0;

CREATE TABLE IF NOT EXISTS referral_tiers (
    id                 SERIAL PRIMARY KEY,
    title              TEXT NOT NULL,
    required_referrals INT NOT NULL,
    reward_usdt        NUMERIC(12, 4) DEFAULT 0,
    commission_percent NUMERIC(5, 2) DEFAULT 0,
    is_active          BOOLEAN DEFAULT TRUE,
    sort_order         INT DEFAULT 0,
    created_at         TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reward_quests (
    id              SERIAL PRIMARY KEY,
    title           TEXT NOT NULL,
    description     TEXT DEFAULT '',
    platform_filter TEXT DEFAULT 'any',
    target_count    INT NOT NULL,
    reward_usdt     NUMERIC(12, 4) NOT NULL,
    is_active       BOOLEAN DEFAULT TRUE,
    sort_order      INT DEFAULT 0,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_reward_claims (
    id            SERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    reward_type   TEXT NOT NULL,
    reward_ref_id INT NOT NULL,
    reward_usdt   NUMERIC(12, 4) NOT NULL,
    claimed_at    TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (user_id, reward_type, reward_ref_id)
);

CREATE TABLE IF NOT EXISTS commission_logs (
    id                 SERIAL PRIMARY KEY,
    referrer_id        BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    referee_id         BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    source_task_id     INT,
    source_amount      NUMERIC(12, 4) NOT NULL,
    commission_percent NUMERIC(5, 2) NOT NULL,
    commission_usdt    NUMERIC(12, 4) NOT NULL,
    created_at         TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_users_referrer_id ON users (referrer_id);
CREATE INDEX IF NOT EXISTS idx_users_total_earned ON users (total_earned DESC);
CREATE INDEX IF NOT EXISTS idx_users_tasks_completed_count ON users (tasks_completed_count DESC);
CREATE INDEX IF NOT EXISTS idx_commission_logs_referrer_created ON commission_logs (referrer_id, created_at DESC);

INSERT INTO settings (key, value) VALUES
    ('simple_ref_enabled', 'true'),
    ('adv_ref_enabled', 'true'),
    ('adv_ref_require_force_join', 'true'),
    ('adv_ref_require_x_connect', 'true'),
    ('adv_ref_min_tasks', '1'),
    ('adv_ref_task_platform', 'twitter'),
    ('commission_mode', 'QUALIFIED_REFERRAL'),
    ('commission_base_percent', '5')
ON CONFLICT (key) DO NOTHING;

INSERT INTO referral_tiers (title, required_referrals, reward_usdt, commission_percent, is_active, sort_order)
SELECT v.title, v.required_referrals, v.reward_usdt, v.commission_percent, TRUE, v.sort_order
FROM (VALUES
    ('Tier 1 — Starter Squad', 3, 0.15::NUMERIC(12, 4), 0.00::NUMERIC(5, 2), 1),
    ('Tier 2 — Growth Builder', 10, 0.60::NUMERIC(12, 4), 5.00::NUMERIC(5, 2), 2),
    ('Tier 3 — Elite Partner', 25, 2.00::NUMERIC(12, 4), 10.00::NUMERIC(5, 2), 3)
) AS v(title, required_referrals, reward_usdt, commission_percent, sort_order)
WHERE NOT EXISTS (SELECT 1 FROM referral_tiers LIMIT 1);

INSERT INTO reward_quests (title, description, platform_filter, target_count, reward_usdt, is_active, sort_order)
SELECT v.title, v.description, v.platform_filter, v.target_count, v.reward_usdt, TRUE, v.sort_order
FROM (VALUES
    ('Complete 10 X (Twitter) Tasks', 'Complete 10 valid X (Twitter) tasks to earn a bonus USDT reward.', 'twitter', 10, 0.25::NUMERIC(12, 4), 1),
    ('Complete 15 Total Tasks', 'Complete 15 valid tasks across any platform to unlock this milestone reward.', 'any', 15, 0.30::NUMERIC(12, 4), 2)
) AS v(title, description, platform_filter, target_count, reward_usdt, sort_order)
WHERE NOT EXISTS (SELECT 1 FROM reward_quests LIMIT 1);

-- ------------------------------------------------------------------
-- Phase TT-1 Migration: TikTok Account Linking & Task Columns
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_tiktok_accounts (
    user_id         BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    tt_user_id      TEXT UNIQUE NOT NULL,
    tt_sec_uid      TEXT,
    tt_username     TEXT NOT NULL,
    display_name    TEXT,
    followers_count INT DEFAULT 0,
    following_count INT DEFAULT 0,
    likes_count     BIGINT DEFAULT 0,
    video_count     INT DEFAULT 0,
    is_private      BOOLEAN DEFAULT FALSE,
    verified_at     TIMESTAMPTZ DEFAULT NOW(),
    last_synced_at  TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_user_tiktok_accounts_username ON user_tiktok_accounts (LOWER(tt_username));

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tt_handle TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tt_sec_uid TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tt_video_id TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS min_likes BIGINT DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS min_videos INT DEFAULT 0;

INSERT INTO settings (key, value) VALUES
    ('tt_tasks_enabled', 'true'),
    ('tt_sync_interval_days', '7'),
    ('adv_ref_require_tt_connect', 'false')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase P-1 Migration: Multi-Payment System (BEP-20 & Binance UID)
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS binance_uid TEXT;

ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS payment_method TEXT DEFAULT 'bep20';
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS fee_amount NUMERIC(12, 4) DEFAULT 0;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS net_amount NUMERIC(12, 4);

UPDATE withdrawals SET payment_method = 'bep20' WHERE payment_method IS NULL;
UPDATE withdrawals SET fee_amount = 0 WHERE fee_amount IS NULL;
UPDATE withdrawals SET net_amount = amount WHERE net_amount IS NULL;

INSERT INTO settings (key, value) VALUES
    ('bep20_enabled', 'true'),
    ('bep20_min_withdraw', '1.00'),
    ('bep20_fee_type', 'fixed'),
    ('bep20_fee_value', '0.30'),
    ('binance_uid_enabled', 'true'),
    ('binance_uid_min_withdraw', '0.50'),
    ('binance_uid_fee_type', 'fixed'),
    ('binance_uid_fee_value', '0')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase A-1 Migration: AdsGram Monetization System (Rewarded, Tasks, Interstitial)
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ad_events (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    ad_type      TEXT NOT NULL,
    block_id     TEXT,
    reward_usdt  NUMERIC(12, 4) DEFAULT 0,
    status       TEXT DEFAULT 'credited',
    external_ref TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ad_events_user_type_date ON ad_events (user_id, ad_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ad_events_created_at ON ad_events (created_at DESC);

INSERT INTO settings (key, value) VALUES
    ('ads_enabled', 'true'),
    ('ads_rewarded_enabled', 'true'),
    ('ads_rewarded_block_id', ''),
    ('ads_rewarded_payout', '0.0005'),
    ('ads_rewarded_daily_limit', '15'),
    ('ads_rewarded_cooldown_sec', '60'),
    ('ads_task_enabled', 'true'),
    ('ads_task_block_id', ''),
    ('ads_task_payout', '0.0010'),
    ('ads_task_daily_limit', '20'),
    ('ads_interstitial_enabled', 'true'),
    ('ads_interstitial_block_id', ''),
    ('ads_interstitial_cooldown_sec', '600'),
    ('ads_interstitial_every_n_tasks', '3'),
    ('ads_commission_enabled', 'false')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase G-1 Migration: Direct-Open Force-Join Toggle & Terms Gate
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS terms_accepted BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMPTZ;

INSERT INTO settings (key, value) VALUES
    ('miniapp_force_join_enabled', 'true')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase N-1 Migration: Real-Time Notifications, Filtered Task Alerts & Daily Streak (TM Token)
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS tm_balance NUMERIC(14, 2) NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS tm_total_earned NUMERIC(14, 2) NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS streak_days INT NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS best_streak INT NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_checkin_date DATE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_streak_reminder_date DATE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_commission BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_tasks BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_streak BOOLEAN NOT NULL DEFAULT TRUE;

CREATE TABLE IF NOT EXISTS tm_transactions (
    id         BIGSERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    amount     NUMERIC(14, 2) NOT NULL,
    tx_type    TEXT NOT NULL,
    note       TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tm_tx_user_date ON tm_transactions (user_id, created_at DESC);

INSERT INTO settings (key, value) VALUES
    ('commission_notify_enabled', 'true'),
    ('streak_enabled', 'true'),
    ('streak_rewards_csv', '10,15,20,30,40,50,100'),
    ('streak_requirement_type', 'none'),
    ('streak_requirement_count', '1'),
    ('streak_reminder_enabled', 'true'),
    ('streak_reminder_time', '19:30'),
    ('streak_timezone', 'Asia/Dhaka')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase AF-1 Migration: Multi-Layer Anti-Fraud, Device Lock & Per-Task Organic Filter
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS trust_status TEXT DEFAULT 'organic';
ALTER TABLE users ADD COLUMN IF NOT EXISTS duplicate_reason TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS primary_user_id BIGINT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS primary_device_id TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS hardware_hash TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS risk_score INT DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_vpn_flagged BOOLEAN DEFAULT FALSE;

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS allow_duplicates BOOLEAN DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS user_devices (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    device_id     TEXT NOT NULL,
    hardware_hash TEXT,
    ip_address    TEXT,
    user_agent    TEXT,
    first_seen_at TIMESTAMPTZ DEFAULT NOW(),
    last_seen_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (user_id, device_id)
);

CREATE INDEX IF NOT EXISTS idx_user_devices_device_first ON user_devices (device_id, first_seen_at ASC);
CREATE INDEX IF NOT EXISTS idx_user_devices_hw_hash ON user_devices (hardware_hash);
CREATE INDEX IF NOT EXISTS idx_user_devices_ip ON user_devices (ip_address);

CREATE TABLE IF NOT EXISTS task_device_claims (
    id         BIGSERIAL PRIMARY KEY,
    task_id    BIGINT NOT NULL,
    device_id  TEXT NOT NULL,
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    ip_address TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (task_id, device_id)
);

CREATE INDEX IF NOT EXISTS idx_task_device_claims_created ON task_device_claims (created_at DESC);

CREATE TABLE IF NOT EXISTS payout_identity_locks (
    id             BIGSERIAL PRIMARY KEY,
    identity_type  TEXT NOT NULL,
    identity_value TEXT NOT NULL,
    owner_user_id  BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (identity_type, identity_value)
);

-- Backfill existing wallets, Binance UIDs, and verified X/TikTok handles into payout_identity_locks
INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
SELECT 'bep20_wallet', LOWER(TRIM(wallet_bep20)), user_id
FROM users
WHERE wallet_bep20 IS NOT NULL AND TRIM(wallet_bep20) <> ''
ORDER BY created_at ASC
ON CONFLICT (identity_type, identity_value) DO NOTHING;

INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
SELECT 'binance_uid', LOWER(TRIM(binance_uid)), user_id
FROM users
WHERE binance_uid IS NOT NULL AND TRIM(binance_uid) <> ''
ORDER BY created_at ASC
ON CONFLICT (identity_type, identity_value) DO NOTHING;

INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
SELECT 'x_account', LOWER(TRIM(LTRIM(x_username, '@'))), user_id
FROM user_x_accounts
WHERE x_username IS NOT NULL AND TRIM(x_username) <> ''
ORDER BY verified_at ASC
ON CONFLICT (identity_type, identity_value) DO NOTHING;

INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
SELECT 'tiktok_account', LOWER(TRIM(LTRIM(tt_username, '@'))), user_id
FROM user_tiktok_accounts
WHERE tt_username IS NOT NULL AND TRIM(tt_username) <> ''
ORDER BY verified_at ASC
ON CONFLICT (identity_type, identity_value) DO NOTHING;

INSERT INTO settings (key, value) VALUES
    ('antifraud_enabled', 'true'),
    ('antifraud_block_dup_referrals', 'true'),
    ('antifraud_one_claim_per_device', 'true'),
    ('antifraud_ip_duplicate_detection', 'true'),
    ('antifraud_vpn_check_enabled', 'true'),
    ('antifraud_payout_history_lock', 'true'),
    ('antifraud_default_allow_duplicates', 'false')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase O-1 Migration: Client Order Marketplace (@TaskMineOrderBot)
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS order_clients (
    user_id         BIGINT PRIMARY KEY,
    username        TEXT,
    first_name      TEXT,
    deposit_balance NUMERIC(14, 4) NOT NULL DEFAULT 0,
    total_deposited NUMERIC(14, 4) NOT NULL DEFAULT 0,
    total_spent     NUMERIC(14, 4) NOT NULL DEFAULT 0,
    total_orders    INT NOT NULL DEFAULT 0,
    is_banned       BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS order_packages (
    id                    SERIAL PRIMARY KEY,
    slug                  TEXT UNIQUE NOT NULL,
    platform              TEXT NOT NULL,
    action_type           TEXT NOT NULL,
    title                 TEXT NOT NULL,
    description           TEXT DEFAULT '',
    price_per_1k          NUMERIC(12, 4) NOT NULL,
    default_worker_reward NUMERIC(12, 4) NOT NULL,
    min_qty               INT NOT NULL DEFAULT 50,
    max_qty               INT NOT NULL DEFAULT 50000,
    presets_csv           TEXT NOT NULL DEFAULT '100,250,500,1000,2500,5000',
    is_active             BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order            INT NOT NULL DEFAULT 0
);

INSERT INTO order_packages (
    slug, platform, action_type, title, description,
    price_per_1k, default_worker_reward, min_qty, max_qty, presets_csv, is_active, sort_order
) VALUES
    ('tg_channel_join', 'telegram', 'channel_join', 'Telegram Channel Join', 'Real Telegram users join your public channel with retention monitoring.', 15.0000, 0.0050, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 1),
    ('tg_group_join', 'telegram', 'group_join', 'Telegram Group Join', 'Real Telegram users join your public group with retention monitoring.', 15.0000, 0.0050, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 2),
    ('x_follow', 'x', 'x_follow', 'X (Twitter) Followers', 'Verified X accounts follow your profile.', 18.0000, 0.0060, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 3),
    ('x_like_rt', 'x', 'x_engage_combo', 'X Post Like + Retweet', 'Verified X users like and retweet your target post.', 20.0000, 0.0070, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 4),
    ('x_full_combo', 'x', 'x_engage_combo', 'X Follow + Like + RT + Comment', 'Full X engagement package: follow, like, retweet, and reply.', 28.0000, 0.0100, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 5),
    ('tiktok_follow', 'tiktok', 'tiktok_follow', 'TikTok Followers', 'Verified TikTok users follow your creator profile.', 18.0000, 0.0060, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 6),
    ('tiktok_like_comment', 'tiktok', 'tiktok_engage', 'TikTok Video Like + Comment', 'Verified TikTok users like and comment on your video.', 20.0000, 0.0070, 50, 50000, '100,250,500,1000,2500,5000', TRUE, 7)
ON CONFLICT (slug) DO NOTHING;

CREATE TABLE IF NOT EXISTS client_orders (
    id                     BIGSERIAL PRIMARY KEY,
    order_code             TEXT UNIQUE NOT NULL,
    client_user_id         BIGINT NOT NULL REFERENCES order_clients(user_id) ON DELETE CASCADE,
    package_id             INT REFERENCES order_packages(id),
    platform               TEXT NOT NULL,
    action_type            TEXT NOT NULL,
    task_title             TEXT NOT NULL,
    target_url             TEXT NOT NULL,
    target_chat_id         TEXT,
    target_username        TEXT,
    instructions           TEXT,
    quantity               INT NOT NULL,
    quality_tier           TEXT NOT NULL DEFAULT 'organic',
    retention_hours        INT NOT NULL DEFAULT 24,
    extra_options          JSONB NOT NULL DEFAULT '{}'::jsonb,
    base_price_usdt        NUMERIC(12, 4) NOT NULL,
    addon_price_usdt       NUMERIC(12, 4) NOT NULL DEFAULT 0,
    final_price_usdt       NUMERIC(12, 4) NOT NULL,
    payment_method         TEXT,
    payment_reference      TEXT,
    paid_at                TIMESTAMPTZ,
    status                 TEXT NOT NULL DEFAULT 'awaiting_payment',
    admin_worker_reward    NUMERIC(12, 4),
    admin_allow_duplicates BOOLEAN NOT NULL DEFAULT FALSE,
    admin_retention_hours  INT,
    admin_send_push        BOOLEAN NOT NULL DEFAULT FALSE,
    admin_note             TEXT,
    published_task_id      BIGINT,
    reviewed_by            BIGINT,
    reviewed_at            TIMESTAMPTZ,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_client_orders_client_created ON client_orders (client_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_client_orders_status_created ON client_orders (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_client_orders_published_task ON client_orders (published_task_id);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS client_order_id BIGINT;

INSERT INTO settings (key, value) VALUES
    ('order_portal_enabled', 'true'),
    ('order_payment_bep20_address', ''),
    ('order_payment_binance_uid', ''),
    ('order_payment_note', 'Send exact USDT amount via BEP-20 (BSC) or Binance Pay UID, then paste your TxHash or Order ID.'),
    ('order_organic_surcharge_pct', '25'),
    ('order_tg_ret_48h_pct', '15'),
    ('order_tg_ret_72h_pct', '30'),
    ('order_tg_ret_168h_pct', '60'),
    ('order_x_age_90d_pct', '20'),
    ('order_x_age_180d_pct', '35'),
    ('order_min_followers_50_pct', '20'),
    ('order_min_followers_200_pct', '40'),
    ('order_priority_push_fee_usdt', '2.00')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase XR-1 Migration: xRocket Pay API Automatic Payout & Webhook System
-- ------------------------------------------------------------------
ALTER TABLE withdrawals DROP CONSTRAINT IF EXISTS withdrawals_status_check;
ALTER TABLE withdrawals ADD CONSTRAINT withdrawals_status_check
    CHECK (status IN ('pending', 'processing', 'approved', 'paid', 'rejected'));

ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS provider TEXT DEFAULT 'manual';
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS external_payout_id TEXT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS client_payout_id TEXT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS provider_status TEXT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS provider_error TEXT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ;

UPDATE withdrawals SET provider = 'manual' WHERE provider IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_withdrawals_client_payout_id
    ON withdrawals (client_payout_id)
    WHERE client_payout_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_withdrawals_external_payout_id
    ON withdrawals (external_payout_id)
    WHERE external_payout_id IS NOT NULL;

INSERT INTO settings (key, value) VALUES
    ('xrocket_enabled', 'false'),
    ('xrocket_api_key', ''),
    ('xrocket_api_base_url', 'https://pay.api.xrocket.exchange'),
    ('xrocket_webhook_secret', ''),
    ('xrocket_payout_mode', 'auto_guarded'),
    ('xrocket_asset', 'USDT'),
    ('xrocket_min_withdraw', '0.10'),
    ('xrocket_max_auto_amount', '2.00'),
    ('xrocket_fee_pct', '0'),
    ('xrocket_require_organic', 'true')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase BC-1 Migration: Premium Emoji & Styled Multi-Button Broadcast Studio
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS broadcast_campaigns (
    id              BIGSERIAL PRIMARY KEY,
    title           TEXT,
    media_type      TEXT DEFAULT 'text',
    media_file_id   TEXT,
    html_content    TEXT NOT NULL DEFAULT '',
    raw_text        TEXT,
    entities_json   JSONB DEFAULT '[]'::jsonb,
    buttons_json    JSONB DEFAULT '[]'::jsonb,
    audience_filter TEXT DEFAULT 'all',
    pin_message     BOOLEAN DEFAULT FALSE,
    is_template     BOOLEAN DEFAULT FALSE,
    status          TEXT DEFAULT 'draft',
    scheduled_at    TIMESTAMPTZ,
    total_targets   INT DEFAULT 0,
    sent_count      INT DEFAULT 0,
    failed_count    INT DEFAULT 0,
    blocked_count   INT DEFAULT 0,
    last_user_id    BIGINT DEFAULT 0,
    created_by      BIGINT,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    completed_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_broadcast_campaigns_status_sched
    ON broadcast_campaigns (status, scheduled_at);

CREATE INDEX IF NOT EXISTS idx_broadcast_campaigns_templates
    ON broadcast_campaigns (is_template, created_at DESC)
    WHERE is_template = TRUE;

-- ------------------------------------------------------------------
-- Phase F-1 Migration: TM Token Shop, Exchange Vault & Promo Code Dropper
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS streak_freezes INT DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS boost_pct INT DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS boost_expires_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS tm_daily_swap_pool (
    pool_date    DATE PRIMARY KEY,
    usdt_swapped NUMERIC(14, 4) DEFAULT 0,
    tm_burned    NUMERIC(14, 2) DEFAULT 0,
    swap_count   INT DEFAULT 0,
    updated_at   TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tm_shop_orders (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    item_type     TEXT NOT NULL,
    tm_spent      NUMERIC(14, 2) NOT NULL,
    reward_type   TEXT,
    reward_amount NUMERIC(14, 4) DEFAULT 0,
    meta_json     JSONB DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tm_shop_user_date
    ON tm_shop_orders (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS promo_codes (
    id                BIGSERIAL PRIMARY KEY,
    code              TEXT UNIQUE NOT NULL,
    reward_type       TEXT NOT NULL,
    reward_amount     NUMERIC(14, 4) NOT NULL,
    max_claims        INT NOT NULL DEFAULT 100,
    claimed_count     INT NOT NULL DEFAULT 0,
    organic_only      BOOLEAN DEFAULT TRUE,
    requirement_type  TEXT DEFAULT 'none',
    requirement_count INT DEFAULT 1,
    is_active         BOOLEAN DEFAULT TRUE,
    expires_at        TIMESTAMPTZ,
    created_by        BIGINT,
    created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS promo_claims (
    id            BIGSERIAL PRIMARY KEY,
    promo_id      BIGINT NOT NULL REFERENCES promo_codes(id) ON DELETE CASCADE,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    device_id     TEXT,
    reward_type   TEXT NOT NULL,
    reward_amount NUMERIC(14, 4) NOT NULL,
    claimed_at    TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (promo_id, user_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_promo_claims_device
    ON promo_claims (promo_id, device_id)
    WHERE device_id IS NOT NULL AND device_id <> '';

INSERT INTO settings (key, value) VALUES
    ('tm_shop_enabled', 'true'),
    ('tm_freeze_cost', '100'),
    ('tm_freeze_max_hold', '3'),
    ('tm_booster_cost', '250'),
    ('tm_booster_pct', '10'),
    ('tm_booster_hours', '24'),
    ('tm_crate_enabled', 'true'),
    ('tm_crate_cost', '50'),
    ('tm_crate_daily_limit', '3'),
    ('tm_swap_enabled', 'true'),
    ('tm_swap_rate_tm_per_usdt', '10000'),
    ('tm_swap_min_tm', '500'),
    ('tm_swap_user_daily_cap_usdt', '0.50'),
    ('tm_swap_global_daily_cap_usdt', '10.00'),
    ('tm_swap_organic_only', 'true')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase F-2 Migration: Order Marketplace xRocket Deposits & Client Wallet Ledger
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS order_deposit_invoices (
    id                  BIGSERIAL PRIMARY KEY,
    client_invoice_id   TEXT UNIQUE NOT NULL,
    external_invoice_id TEXT,
    client_user_id      BIGINT NOT NULL REFERENCES order_clients(user_id) ON DELETE CASCADE,
    amount_usdt         NUMERIC(14, 4) NOT NULL,
    bonus_usdt          NUMERIC(14, 4) DEFAULT 0,
    currency            TEXT DEFAULT 'USDT',
    status              TEXT DEFAULT 'active',
    payment_link        TEXT,
    webhook_event_id    TEXT UNIQUE,
    expires_at          TIMESTAMPTZ,
    paid_at             TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_order_dep_inv_client_created
    ON order_deposit_invoices (client_user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_order_dep_inv_external
    ON order_deposit_invoices (external_invoice_id);

CREATE TABLE IF NOT EXISTS order_balance_transactions (
    id             BIGSERIAL PRIMARY KEY,
    client_user_id BIGINT NOT NULL REFERENCES order_clients(user_id) ON DELETE CASCADE,
    tx_type        TEXT NOT NULL,
    amount_usdt    NUMERIC(14, 4) NOT NULL,
    balance_after  NUMERIC(14, 4) NOT NULL,
    reference_id   TEXT,
    note           TEXT,
    created_at     TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_order_bal_tx_user_date
    ON order_balance_transactions (client_user_id, created_at DESC);

INSERT INTO settings (key, value) VALUES
    ('order_xrocket_deposit_enabled', 'true'),
    ('order_min_deposit_usdt', '2.00'),
    ('order_max_deposit_usdt', '500.00'),
    ('order_deposit_presets_csv', '5,10,25,50,100'),
    ('order_deposit_bonus_pct', '0'),
    ('order_invoice_expiry_minutes', '60')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase F-3 Migration: Telegram Anti-Leave Watcher, Account Health & Weekly Sprint
-- ------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS warning_count INT DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS max_warnings_reached_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS clawback_total_usdt NUMERIC(14, 4) DEFAULT 0;

CREATE TABLE IF NOT EXISTS task_retention_watches (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    task_id         BIGINT NOT NULL,
    client_order_id BIGINT,
    chat_id         TEXT NOT NULL,
    task_title      TEXT,
    reward_usdt     NUMERIC(14, 4) NOT NULL,
    retention_hours INT NOT NULL DEFAULT 24,
    joined_at       TIMESTAMPTZ DEFAULT NOW(),
    expires_at      TIMESTAMPTZ NOT NULL,
    last_checked_at TIMESTAMPTZ,
    status          TEXT DEFAULT 'watching',
    clawback_at     TIMESTAMPTZ,
    UNIQUE (user_id, task_id)
);

CREATE INDEX IF NOT EXISTS idx_retention_watching
    ON task_retention_watches (status, expires_at, last_checked_at);

CREATE TABLE IF NOT EXISTS user_warnings_log (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    reason        TEXT NOT NULL,
    task_id       BIGINT,
    clawback_usdt NUMERIC(14, 4) DEFAULT 0,
    note          TEXT,
    pardoned      BOOLEAN DEFAULT FALSE,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_warnings_user_date
    ON user_warnings_log (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS weekly_sprints (
    id              BIGSERIAL PRIMARY KEY,
    week_key        TEXT UNIQUE NOT NULL,
    starts_at       TIMESTAMPTZ NOT NULL,
    ends_at         TIMESTAMPTZ NOT NULL,
    status          TEXT DEFAULT 'active',
    total_usdt_paid NUMERIC(14, 4) DEFAULT 0,
    total_tm_paid   NUMERIC(14, 2) DEFAULT 0,
    finalized_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS weekly_sprint_winners (
    id                 BIGSERIAL PRIMARY KEY,
    sprint_id          BIGINT NOT NULL REFERENCES weekly_sprints(id) ON DELETE CASCADE,
    category           TEXT NOT NULL,
    rank               INT NOT NULL,
    user_id            BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    score              INT NOT NULL,
    prize_type         TEXT NOT NULL,
    prize_amount       NUMERIC(14, 4) NOT NULL,
    payout_method      TEXT,
    payout_status      TEXT DEFAULT 'pending',
    external_payout_id TEXT,
    paid_at            TIMESTAMPTZ,
    UNIQUE (sprint_id, category, rank),
    UNIQUE (sprint_id, category, user_id)
);

INSERT INTO settings (key, value) VALUES
    ('antileave_enabled', 'true'),
    ('antileave_check_interval_minutes', '60'),
    ('antileave_max_warnings', '5'),
    ('antileave_reopen_slot', 'true'),
    ('antileave_restrict_on_max', 'true'),
    ('sprint_enabled', 'true'),
    ('sprint_timezone', 'UTC'),
    ('sprint_auto_xrocket_payout', 'true'),
    ('sprint_min_ref_score', '3'),
    ('sprint_min_miner_score', '5'),
    ('sprint_ref_prizes_json', '{"1":{"type":"usdt","amount":3.0},"2":{"type":"usdt","amount":2.0},"3":{"type":"usdt","amount":1.0},"4":{"type":"tm","amount":250},"5":{"type":"tm","amount":200},"6":{"type":"tm","amount":150},"7":{"type":"tm","amount":150},"8":{"type":"tm","amount":100},"9":{"type":"tm","amount":100},"10":{"type":"tm","amount":100}}'),
    ('sprint_miner_prizes_json', '{"1":{"type":"usdt","amount":2.5},"2":{"type":"usdt","amount":1.5},"3":{"type":"usdt","amount":1.0},"4":{"type":"tm","amount":250},"5":{"type":"tm","amount":200},"6":{"type":"tm","amount":150},"7":{"type":"tm","amount":150},"8":{"type":"tm","amount":100},"9":{"type":"tm","amount":100},"10":{"type":"tm","amount":100}}')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Community & Social Links Settings (Admin-Managed Profile Links)
-- ------------------------------------------------------------------
INSERT INTO settings (key, value) VALUES
    ('link_official_channel', ''),
    ('link_task_channel', ''),
    ('link_payouts_channel', ''),
    ('link_community_group', ''),
    ('link_support', ''),
    ('link_youtube', ''),
    ('link_twitter', ''),
    ('link_tiktok', ''),
    ('link_instagram', '')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase PC-1 Migration: Admin Payout Command Center & xRocket Fees
-- ------------------------------------------------------------------
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS gross_amount NUMERIC(14, 4);
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS fee_amount NUMERIC(14, 4) DEFAULT 0;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS net_amount NUMERIC(14, 4);
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_by BIGINT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_by_name TEXT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_mode TEXT DEFAULT 'manual';
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS reject_reason TEXT;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_at TIMESTAMPTZ;

UPDATE withdrawals
SET gross_amount = amount
WHERE gross_amount IS NULL;

UPDATE withdrawals
SET net_amount = GREATEST(0, COALESCE(gross_amount, amount) - COALESCE(fee_amount, 0))
WHERE net_amount IS NULL;

UPDATE withdrawals
SET processed_at = COALESCE(paid_at, created_at)
WHERE processed_at IS NULL AND status IN ('paid', 'approved', 'rejected');

CREATE INDEX IF NOT EXISTS idx_withdrawals_status_created
    ON withdrawals (status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_withdrawals_processed_by
    ON withdrawals (processed_by, status, processed_at DESC);

CREATE INDEX IF NOT EXISTS idx_withdrawals_paid_date
    ON withdrawals (status, COALESCE(paid_at, processed_at, created_at) DESC);

INSERT INTO settings (key, value) VALUES
    ('xrocket_fee_pct', '0'),
    ('xrocket_fee_fixed', '0'),
    ('payout_stats_timezone', 'UTC')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase G-1 Migration: Instagram (HikerAPI), Rate Limits & Task Detail Modal
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_instagram_accounts (
    user_id         BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    ig_user_id      TEXT UNIQUE NOT NULL,
    username        TEXT NOT NULL,
    full_name       TEXT,
    follower_count  INT DEFAULT 0,
    following_count INT DEFAULT 0,
    media_count     INT DEFAULT 0,
    is_private      BOOLEAN DEFAULT FALSE,
    is_verified     BOOLEAN DEFAULT FALSE,
    profile_pic_url TEXT,
    verified_at     TIMESTAMPTZ DEFAULT NOW(),
    last_synced_at  TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_user_instagram_username
    ON user_instagram_accounts (LOWER(username));

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS instruction_text TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS instruction_image_url TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS requires_screenshot BOOLEAN DEFAULT FALSE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS countdown_seconds INT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS ig_media_pk TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS ig_required_keyword TEXT;

INSERT INTO settings (key, value) VALUES
    ('instagram_enabled', 'false'),
    ('hikerapi_api_key', ''),
    ('instagram_min_followers', '0'),
    ('instagram_min_posts', '0'),
    ('social_bind_ttl_seconds', '900'),
    ('social_bind_verify_cooldown_seconds', '60'),
    ('task_submit_countdown_seconds', '30'),
    ('task_fail_cooldown_seconds', '120')
ON CONFLICT (key) DO NOTHING;

-- ------------------------------------------------------------------
-- Phase TT-2 Migration: ScrapeCreators TikTok Provider
-- ------------------------------------------------------------------
INSERT INTO settings (key, value) VALUES
    ('scrapecreators_api_key', ''),
    ('tiktok_provider', 'scrapecreators'),
    ('tiktok_min_followers', '0')
ON CONFLICT (key) DO NOTHING;

UPDATE settings
SET value = 'scrapecreators'
WHERE key = 'tiktok_provider';






