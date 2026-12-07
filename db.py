import json
import logging
import math
import time
from datetime import datetime
from decimal import Decimal
from html import escape
from typing import Any, Optional
from zoneinfo import ZoneInfo

import asyncpg
from aiogram import Bot
from redis.asyncio import Redis

from emojis import e
from realtime import publish_user_event, set_realtime_redis

logger = logging.getLogger(__name__)

SETTINGS_CACHE_KEY = "bot:settings:all"
CHANNELS_CACHE_KEY = "bot:force_channels:active"
IP_SEEN_KEY = "ip:seen"
IP_RL_PREFIX = "ip:rl:"
PENDING_TASK_PREFIX = "pending:task:"
PREFS_PREFIX = "prefs:"
X_VERIFY_PREFIX = "x:verify:"
X_RL_PREFIX = "rl:xconnect:"
TT_VERIFY_PREFIX = "tt:verify:"
TT_RL_PREFIX = "rl:ttconnect:"
CACHE_TTL_SECONDS = 60

DEFAULT_USER_PREFS: dict[str, bool] = {
    "haptics": True,
    "animations": True,
    "toasts": True,
}

DEFAULT_SETTINGS: dict[str, str] = {
    "ref_reward": "0.05",
    "ref_condition": "BOTH",
    "min_withdraw": "1.00",
    "payout_channel_id": "",
    "max_warnings_ban": "3",
    "ip_verify_enabled": "true",
    "task_channel": "",
    "task_channel_enabled": "true",
    "payout_channel_enabled": "true",
    "x_tasks_enabled": "true",
    "x_sync_interval_days": "7",
    "tt_tasks_enabled": "true",
    "tt_sync_interval_days": "7",
    "simple_ref_enabled": "true",
    "adv_ref_enabled": "true",
    "adv_ref_require_force_join": "true",
    "adv_ref_require_x_connect": "true",
    "adv_ref_require_tt_connect": "false",
    "adv_ref_min_tasks": "1",
    "adv_ref_task_platform": "twitter",
    "commission_mode": "QUALIFIED_REFERRAL",
    "commission_base_percent": "5",
    "bep20_enabled": "true",
    "bep20_min_withdraw": "1.00",
    "bep20_fee_type": "fixed",
    "bep20_fee_value": "0.30",
    "binance_uid_enabled": "true",
    "binance_uid_min_withdraw": "0.50",
    "binance_uid_fee_type": "fixed",
    "binance_uid_fee_value": "0",
    "ads_enabled": "true",
    "ads_rewarded_enabled": "true",
    "ads_rewarded_block_id": "",
    "ads_rewarded_payout": "0.0005",
    "ads_rewarded_daily_limit": "15",
    "ads_rewarded_cooldown_sec": "60",
    "ads_task_enabled": "true",
    "ads_task_block_id": "",
    "ads_task_payout": "0.0010",
    "ads_task_daily_limit": "20",
    "ads_interstitial_enabled": "true",
    "ads_interstitial_block_id": "",
    "ads_interstitial_cooldown_sec": "600",
    "ads_interstitial_every_n_tasks": "3",
    "ads_commission_enabled": "false",
    "miniapp_force_join_enabled": "true",
    "commission_notify_enabled": "true",
    "streak_enabled": "true",
    "streak_rewards_csv": "10,15,20,30,40,50,100",
    "streak_requirement_type": "none",
    "streak_requirement_count": "1",
    "streak_reminder_enabled": "true",
    "streak_reminder_time": "19:30",
    "streak_timezone": "Asia/Dhaka",
    "antifraud_enabled": "true",
    "antifraud_block_dup_referrals": "true",
    "antifraud_one_claim_per_device": "true",
    "antifraud_ip_duplicate_detection": "true",
    "antifraud_vpn_check_enabled": "true",
    "antifraud_payout_history_lock": "true",
    "antifraud_default_allow_duplicates": "false",
    "order_portal_enabled": "true",
    "order_payment_bep20_address": "",
    "order_payment_binance_uid": "",
    "order_payment_note": "Send exact USDT amount via BEP-20 (BSC) or Binance Pay UID, then paste your TxHash or Order ID.",
    "order_organic_surcharge_pct": "25",
    "order_tg_ret_48h_pct": "15",
    "order_tg_ret_72h_pct": "30",
    "order_tg_ret_168h_pct": "60",
    "order_x_age_90d_pct": "20",
    "order_x_age_180d_pct": "35",
    "order_min_followers_50_pct": "20",
    "order_min_followers_200_pct": "40",
    "order_priority_push_fee_usdt": "2.00",
    "xrocket_enabled": "false",
    "xrocket_api_key": "",
    "xrocket_api_base_url": "https://pay.api.xrocket.exchange",
    "xrocket_webhook_secret": "",
    "xrocket_payout_mode": "auto_guarded",
    "xrocket_asset": "USDT",
    "xrocket_min_withdraw": "0.10",
    "xrocket_max_auto_amount": "2.00",
    "xrocket_fee_pct": "0",
    "xrocket_fee_fixed": "0",
    "xrocket_require_organic": "true",
    "payout_stats_timezone": "UTC",
    # Phase G-1: Instagram (HikerAPI), Rate Limits & Task Timers
    "instagram_enabled": "false",
    "hikerapi_api_key": "",
    "instagram_min_followers": "0",
    "instagram_min_posts": "0",
    "social_bind_ttl_seconds": "900",
    "social_bind_verify_cooldown_seconds": "60",
    "task_submit_countdown_seconds": "30",
    "task_fail_cooldown_seconds": "120",
    # Phase TT-2: ScrapeCreators TikTok Provider
    "scrapecreators_api_key": "",
    "tiktok_provider": "scrapecreators",
    "tiktok_min_followers": "0",
    # Phase F-2: Client Order xRocket Deposit & Balance Checkout
    "order_xrocket_deposit_enabled": "true",
    "order_min_deposit_usdt": "2.00",
    "order_max_deposit_usdt": "500.00",
    "order_deposit_presets_csv": "5,10,25,50,100",
    "order_deposit_bonus_pct": "0",
    "order_invoice_expiry_minutes": "60",
    # Phase F-3: Telegram Anti-Leave Watcher, Account Health & Weekly Sprint
    "antileave_enabled": "true",
    "antileave_check_interval_minutes": "60",
    "antileave_max_warnings": "5",
    "antileave_reopen_slot": "true",
    "antileave_restrict_on_max": "true",
    "sprint_enabled": "true",
    "sprint_timezone": "UTC",
    "sprint_auto_xrocket_payout": "true",
    "sprint_min_ref_score": "3",
    "sprint_min_miner_score": "5",
    "sprint_ref_prizes_json": '{"1":{"type":"usdt","amount":3.0},"2":{"type":"usdt","amount":2.0},"3":{"type":"usdt","amount":1.0},"4":{"type":"tm","amount":250},"5":{"type":"tm","amount":200},"6":{"type":"tm","amount":150},"7":{"type":"tm","amount":150},"8":{"type":"tm","amount":100},"9":{"type":"tm","amount":100},"10":{"type":"tm","amount":100}}',
    "sprint_miner_prizes_json": '{"1":{"type":"usdt","amount":2.5},"2":{"type":"usdt","amount":1.5},"3":{"type":"usdt","amount":1.0},"4":{"type":"tm","amount":250},"5":{"type":"tm","amount":200},"6":{"type":"tm","amount":150},"7":{"type":"tm","amount":150},"8":{"type":"tm","amount":100},"9":{"type":"tm","amount":100},"10":{"type":"tm","amount":100}}',
    # Community & Social Links (Admin-Managed Profile Links)
    "link_official_channel": "",
    "link_task_channel": "",
    "link_payouts_channel": "",
    "link_community_group": "",
    "link_support": "",
    "link_youtube": "",
    "link_twitter": "",
    "link_tiktok": "",
    "link_instagram": "",
}


class Database:
    """Async PostgreSQL (Supabase) + Redis caching layer."""

    def __init__(self, database_url: str, redis_url: str = "") -> None:
        self._database_url = database_url
        self._redis_url = redis_url
        self.pool: Optional[asyncpg.Pool] = None
        self.redis: Optional[Redis] = None
        self._pending_tasks_fallback: dict[int, int] = {}
        self._locks_fallback: set[str] = set()
        self._prefs_fallback: dict[int, dict[str, bool]] = {}
        self._x_verify_fallback: dict[int, tuple[dict[str, str], float]] = {}
        self._x_rl_fallback: dict[int, list[float]] = {}
        self._tt_verify_fallback: dict[int, tuple[dict[str, str], float]] = {}
        self._tt_rl_fallback: dict[int, list[float]] = {}

    async def connect(self) -> None:
        if not self._database_url:
            raise ValueError("DATABASE_URL is required")

        # statement_cache_size=0 ensures compatibility with Supabase PgBouncer transaction pooling
        self.pool = await asyncpg.create_pool(
            dsn=self._database_url,
            min_size=2,
            max_size=10,
            statement_cache_size=0,
        )

        if self._redis_url:
            try:
                self.redis = Redis.from_url(self._redis_url, decode_responses=True)
                await self.redis.ping()
                logger.info("Connected to Redis cache.")
            except Exception as exc:
                logger.warning("Redis unavailable (%s); continuing without Redis cache.", exc)
                self.redis = None
        set_realtime_redis(self.redis)
        await self.run_phase_r1_migration()
        await self.run_phase_tt1_migration()
        await self.run_phase_p1_migration()
        await self.run_phase_a1_migration()
        await self.run_phase_g1_migration()
        await self.run_phase_n1_migration()
        await self.run_phase_af1_migration()
        await self.run_phase_o1_migration()
        await self.run_phase_xr1_migration()
        await self.run_phase_bc1_migration()
        await self.run_phase_f1_migration()
        await self.run_phase_f2_migration()
        await self.run_phase_f3_migration()
        await self.run_phase_pc1_migration()
        await self.run_phase_ig1_migration()

    async def run_phase_r1_migration(self) -> None:
        """Safely apply Phase R-1 schema tables, columns, indexes, and starter seeds."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS adv_referral_qualified BOOLEAN DEFAULT FALSE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS commission_earned NUMERIC(12, 4) DEFAULT 0",
            """
            CREATE TABLE IF NOT EXISTS referral_tiers (
                id                 SERIAL PRIMARY KEY,
                title              TEXT NOT NULL,
                required_referrals INT NOT NULL,
                reward_usdt        NUMERIC(12, 4) DEFAULT 0,
                commission_percent NUMERIC(5, 2) DEFAULT 0,
                is_active          BOOLEAN DEFAULT TRUE,
                sort_order         INT DEFAULT 0,
                created_at         TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            """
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
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS user_reward_claims (
                id            SERIAL PRIMARY KEY,
                user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                reward_type   TEXT NOT NULL,
                reward_ref_id INT NOT NULL,
                reward_usdt   NUMERIC(12, 4) NOT NULL,
                claimed_at    TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (user_id, reward_type, reward_ref_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS commission_logs (
                id                 SERIAL PRIMARY KEY,
                referrer_id        BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                referee_id         BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                source_task_id     INT,
                source_amount      NUMERIC(12, 4) NOT NULL,
                commission_percent NUMERIC(5, 2) NOT NULL,
                commission_usdt    NUMERIC(12, 4) NOT NULL,
                created_at         TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_users_referrer_id ON users (referrer_id)",
            "CREATE INDEX IF NOT EXISTS idx_users_total_earned ON users (total_earned DESC)",
            "CREATE INDEX IF NOT EXISTS idx_users_tasks_completed_count ON users (tasks_completed_count DESC)",
            "CREATE INDEX IF NOT EXISTS idx_commission_logs_referrer_created ON commission_logs (referrer_id, created_at DESC)",
            """
            INSERT INTO settings (key, value) VALUES
                ('simple_ref_enabled', 'true'),
                ('adv_ref_enabled', 'true'),
                ('adv_ref_require_force_join', 'true'),
                ('adv_ref_require_x_connect', 'true'),
                ('adv_ref_min_tasks', '1'),
                ('adv_ref_task_platform', 'twitter'),
                ('commission_mode', 'QUALIFIED_REFERRAL'),
                ('commission_base_percent', '5')
            ON CONFLICT (key) DO NOTHING
            """,
            """
            INSERT INTO referral_tiers (title, required_referrals, reward_usdt, commission_percent, is_active, sort_order)
            SELECT v.title, v.required_referrals, v.reward_usdt, v.commission_percent, TRUE, v.sort_order
            FROM (VALUES
                ('Tier 1 — Starter Squad', 3, 0.15::NUMERIC(12, 4), 0.00::NUMERIC(5, 2), 1),
                ('Tier 2 — Growth Builder', 10, 0.60::NUMERIC(12, 4), 5.00::NUMERIC(5, 2), 2),
                ('Tier 3 — Elite Partner', 25, 2.00::NUMERIC(12, 4), 10.00::NUMERIC(5, 2), 3)
            ) AS v(title, required_referrals, reward_usdt, commission_percent, sort_order)
            WHERE NOT EXISTS (SELECT 1 FROM referral_tiers LIMIT 1)
            """,
            """
            INSERT INTO reward_quests (title, description, platform_filter, target_count, reward_usdt, is_active, sort_order)
            SELECT v.title, v.description, v.platform_filter, v.target_count, v.reward_usdt, TRUE, v.sort_order
            FROM (VALUES
                ('Complete 10 X (Twitter) Tasks', 'Complete 10 valid X (Twitter) tasks to earn a bonus USDT reward.', 'twitter', 10, 0.25::NUMERIC(12, 4), 1),
                ('Complete 15 Total Tasks', 'Complete 15 valid tasks across any platform to unlock this milestone reward.', 'any', 15, 0.30::NUMERIC(12, 4), 2)
            ) AS v(title, description, platform_filter, target_count, reward_usdt, sort_order)
            WHERE NOT EXISTS (SELECT 1 FROM reward_quests LIMIT 1)
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase R-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase R-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_tt1_migration(self) -> None:
        """Safely apply Phase TT-1 TikTok schema table, columns, index, and default settings."""
        assert self.pool is not None
        statements = [
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_user_tiktok_accounts_username ON user_tiktok_accounts (LOWER(tt_username))",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tt_handle TEXT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tt_sec_uid TEXT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS target_tt_video_id TEXT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS min_likes BIGINT DEFAULT 0",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS min_videos INT DEFAULT 0",
            """
            INSERT INTO settings (key, value) VALUES
                ('tt_tasks_enabled', 'true'),
                ('tt_sync_interval_days', '7'),
                ('adv_ref_require_tt_connect', 'false')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase TT-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase TT-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_p1_migration(self) -> None:
        """Safely apply Phase P-1 Multi-Payment columns, backfills, and default settings."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS binance_uid TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS payment_method TEXT DEFAULT 'bep20'",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS fee_amount NUMERIC(12, 4) DEFAULT 0",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS net_amount NUMERIC(12, 4)",
            "UPDATE withdrawals SET payment_method = 'bep20' WHERE payment_method IS NULL",
            "UPDATE withdrawals SET fee_amount = 0 WHERE fee_amount IS NULL",
            "UPDATE withdrawals SET net_amount = amount WHERE net_amount IS NULL",
            """
            INSERT INTO settings (key, value) VALUES
                ('bep20_enabled', 'true'),
                ('bep20_min_withdraw', '1.00'),
                ('bep20_fee_type', 'fixed'),
                ('bep20_fee_value', '0.30'),
                ('binance_uid_enabled', 'true'),
                ('binance_uid_min_withdraw', '0.50'),
                ('binance_uid_fee_type', 'fixed'),
                ('binance_uid_fee_value', '0')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase P-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase P-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_a1_migration(self) -> None:
        """Safely apply Phase A-1 AdsGram ad_events table, indexes, and default settings."""
        assert self.pool is not None
        statements = [
            """
            CREATE TABLE IF NOT EXISTS ad_events (
                id           BIGSERIAL PRIMARY KEY,
                user_id      BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                ad_type      TEXT NOT NULL,
                block_id     TEXT,
                reward_usdt  NUMERIC(12, 4) DEFAULT 0,
                status       TEXT DEFAULT 'credited',
                external_ref TEXT,
                created_at   TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_ad_events_user_type_date ON ad_events (user_id, ad_type, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_ad_events_created_at ON ad_events (created_at DESC)",
            """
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
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase A-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase A-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_g1_migration(self) -> None:
        """Safely apply Phase G-1 terms_accepted columns and miniapp_force_join_enabled setting."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS terms_accepted BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMPTZ",
            """
            INSERT INTO settings (key, value) VALUES
                ('miniapp_force_join_enabled', 'true')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase G-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase G-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_n1_migration(self) -> None:
        """Safely apply Phase N-1 notifications, filtered task alerts, and Daily Streak (TM token) schema."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS tm_balance NUMERIC(14, 2) NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS tm_total_earned NUMERIC(14, 2) NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS streak_days INT NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS best_streak INT NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_checkin_date DATE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_streak_reminder_date DATE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMPTZ DEFAULT NOW()",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_commission BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_tasks BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_streak BOOLEAN NOT NULL DEFAULT TRUE",
            """
            CREATE TABLE IF NOT EXISTS tm_transactions (
                id         BIGSERIAL PRIMARY KEY,
                user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                amount     NUMERIC(14, 2) NOT NULL,
                tx_type    TEXT NOT NULL,
                note       TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_tm_tx_user_date ON tm_transactions (user_id, created_at DESC)",
            """
            INSERT INTO settings (key, value) VALUES
                ('commission_notify_enabled', 'true'),
                ('streak_enabled', 'true'),
                ('streak_rewards_csv', '10,15,20,30,40,50,100'),
                ('streak_requirement_type', 'none'),
                ('streak_requirement_count', '1'),
                ('streak_reminder_enabled', 'true'),
                ('streak_reminder_time', '19:30'),
                ('streak_timezone', 'Asia/Dhaka')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase N-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase N-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_af1_migration(self) -> None:
        """Safely apply Phase AF-1 Multi-Layer Anti-Fraud, Device Lock & Per-Task Organic Filter migration."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS trust_status TEXT DEFAULT 'organic'",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS duplicate_reason TEXT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS primary_user_id BIGINT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS primary_device_id TEXT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS hardware_hash TEXT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS risk_score INT DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_vpn_flagged BOOLEAN DEFAULT FALSE",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS allow_duplicates BOOLEAN DEFAULT FALSE",
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_user_devices_device_first ON user_devices (device_id, first_seen_at ASC)",
            "CREATE INDEX IF NOT EXISTS idx_user_devices_hw_hash ON user_devices (hardware_hash)",
            "CREATE INDEX IF NOT EXISTS idx_user_devices_ip ON user_devices (ip_address)",
            """
            CREATE TABLE IF NOT EXISTS task_device_claims (
                id         BIGSERIAL PRIMARY KEY,
                task_id    BIGINT NOT NULL,
                device_id  TEXT NOT NULL,
                user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                ip_address TEXT,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (task_id, device_id)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_task_device_claims_created ON task_device_claims (created_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS payout_identity_locks (
                id             BIGSERIAL PRIMARY KEY,
                identity_type  TEXT NOT NULL,
                identity_value TEXT NOT NULL,
                owner_user_id  BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                created_at     TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (identity_type, identity_value)
            )
            """,
            """
            INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
            SELECT 'bep20_wallet', LOWER(TRIM(wallet_bep20)), user_id
            FROM users
            WHERE wallet_bep20 IS NOT NULL AND TRIM(wallet_bep20) <> ''
            ORDER BY created_at ASC
            ON CONFLICT (identity_type, identity_value) DO NOTHING
            """,
            """
            INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
            SELECT 'binance_uid', LOWER(TRIM(binance_uid)), user_id
            FROM users
            WHERE binance_uid IS NOT NULL AND TRIM(binance_uid) <> ''
            ORDER BY created_at ASC
            ON CONFLICT (identity_type, identity_value) DO NOTHING
            """,
            """
            INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
            SELECT 'x_account', LOWER(TRIM(LTRIM(x_username, '@'))), user_id
            FROM user_x_accounts
            WHERE x_username IS NOT NULL AND TRIM(x_username) <> ''
            ORDER BY verified_at ASC
            ON CONFLICT (identity_type, identity_value) DO NOTHING
            """,
            """
            INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
            SELECT 'tiktok_account', LOWER(TRIM(LTRIM(tt_username, '@'))), user_id
            FROM user_tiktok_accounts
            WHERE tt_username IS NOT NULL AND TRIM(tt_username) <> ''
            ORDER BY verified_at ASC
            ON CONFLICT (identity_type, identity_value) DO NOTHING
            """,
            """
            INSERT INTO settings (key, value) VALUES
                ('antifraud_enabled', 'true'),
                ('antifraud_block_dup_referrals', 'true'),
                ('antifraud_one_claim_per_device', 'true'),
                ('antifraud_ip_duplicate_detection', 'true'),
                ('antifraud_vpn_check_enabled', 'true'),
                ('antifraud_payout_history_lock', 'true'),
                ('antifraud_default_allow_duplicates', 'false')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase AF-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase AF-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_o1_migration(self) -> None:
        """Safely apply Phase O-1 Client Order Marketplace schema, starter packages, and settings."""
        assert self.pool is not None
        statements = [
            """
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
            )
            """,
            "ALTER TABLE order_clients ADD COLUMN IF NOT EXISTS deposit_balance NUMERIC(14, 4) NOT NULL DEFAULT 0",
            "ALTER TABLE order_clients ADD COLUMN IF NOT EXISTS total_deposited NUMERIC(14, 4) NOT NULL DEFAULT 0",
            """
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
            )
            """,
            """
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
            ON CONFLICT (slug) DO NOTHING
            """,
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_client_orders_client_created ON client_orders (client_user_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_client_orders_status_created ON client_orders (status, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_client_orders_published_task ON client_orders (published_task_id)",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS client_order_id BIGINT",
            """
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
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase O-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase O-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_xr1_migration(self) -> None:
        """Safely apply Phase XR-1 xRocket Pay API payout columns, indexes, and default settings."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE withdrawals DROP CONSTRAINT IF EXISTS withdrawals_status_check",
            """
            ALTER TABLE withdrawals ADD CONSTRAINT withdrawals_status_check
                CHECK (status IN ('pending', 'processing', 'approved', 'paid', 'rejected'))
            """,
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS provider TEXT DEFAULT 'manual'",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS external_payout_id TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS client_payout_id TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS provider_status TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS provider_error TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ",
            "UPDATE withdrawals SET provider = 'manual' WHERE provider IS NULL",
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_withdrawals_client_payout_id
                ON withdrawals (client_payout_id)
                WHERE client_payout_id IS NOT NULL
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_withdrawals_external_payout_id
                ON withdrawals (external_payout_id)
                WHERE external_payout_id IS NOT NULL
            """,
            """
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
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase XR-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase XR-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_bc1_migration(self) -> None:
        """Safely apply Phase BC-1 broadcast_campaigns table and indexes."""
        assert self.pool is not None
        statements = [
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_broadcast_campaigns_status_sched ON broadcast_campaigns (status, scheduled_at)",
            "CREATE INDEX IF NOT EXISTS idx_broadcast_campaigns_templates ON broadcast_campaigns (is_template, created_at DESC) WHERE is_template = TRUE",
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            logger.info("Phase BC-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase BC-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_f1_migration(self) -> None:
        """Safely apply Phase F-1 TM Shop, Swap Pool, Streak Freeze, Booster, and Promo Codes schema."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS streak_freezes INT DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS boost_pct INT DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS boost_expires_at TIMESTAMPTZ",
            """
            CREATE TABLE IF NOT EXISTS tm_daily_swap_pool (
                pool_date    DATE PRIMARY KEY,
                usdt_swapped NUMERIC(14, 4) DEFAULT 0,
                tm_burned    NUMERIC(14, 2) DEFAULT 0,
                swap_count   INT DEFAULT 0,
                updated_at   TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS tm_shop_orders (
                id            BIGSERIAL PRIMARY KEY,
                user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                item_type     TEXT NOT NULL,
                tm_spent      NUMERIC(14, 2) NOT NULL,
                reward_type   TEXT,
                reward_amount NUMERIC(14, 4) DEFAULT 0,
                meta_json     JSONB DEFAULT '{}'::jsonb,
                created_at    TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_tm_shop_user_date ON tm_shop_orders (user_id, created_at DESC)",
            """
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
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS promo_claims (
                id            BIGSERIAL PRIMARY KEY,
                promo_id      BIGINT NOT NULL REFERENCES promo_codes(id) ON DELETE CASCADE,
                user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                device_id     TEXT,
                reward_type   TEXT NOT NULL,
                reward_amount NUMERIC(14, 4) NOT NULL,
                claimed_at    TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (promo_id, user_id)
            )
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_promo_claims_device
                ON promo_claims (promo_id, device_id)
                WHERE device_id IS NOT NULL AND device_id <> ''
            """,
            """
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
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase F-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase F-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_f2_migration(self) -> None:
        """Safely apply Phase F-2 Order Marketplace xRocket deposit invoices & wallet ledger."""
        assert self.pool is not None
        statements = [
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_order_dep_inv_client_created ON order_deposit_invoices (client_user_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_order_dep_inv_external ON order_deposit_invoices (external_invoice_id)",
            """
            CREATE TABLE IF NOT EXISTS order_balance_transactions (
                id             BIGSERIAL PRIMARY KEY,
                client_user_id BIGINT NOT NULL REFERENCES order_clients(user_id) ON DELETE CASCADE,
                tx_type        TEXT NOT NULL,
                amount_usdt    NUMERIC(14, 4) NOT NULL,
                balance_after  NUMERIC(14, 4) NOT NULL,
                reference_id   TEXT,
                note           TEXT,
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_order_bal_tx_user_date ON order_balance_transactions (client_user_id, created_at DESC)",
            """
            INSERT INTO settings (key, value) VALUES
                ('order_xrocket_deposit_enabled', 'true'),
                ('order_min_deposit_usdt', '2.00'),
                ('order_max_deposit_usdt', '500.00'),
                ('order_deposit_presets_csv', '5,10,25,50,100'),
                ('order_deposit_bonus_pct', '0'),
                ('order_invoice_expiry_minutes', '60')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase F-2 database migration verified.")
        except Exception as exc:
            logger.warning("Phase F-2 auto-migration skipped/failed: %s", exc)

    async def run_phase_f3_migration(self) -> None:
        """Safely apply Phase F-3 Anti-Leave Watcher, Account Health & Weekly Sprint schema."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS warning_count INT DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS max_warnings_reached_at TIMESTAMPTZ",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS clawback_total_usdt NUMERIC(14, 4) DEFAULT 0",
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_retention_watching ON task_retention_watches (status, expires_at, last_checked_at)",
            """
            CREATE TABLE IF NOT EXISTS user_warnings_log (
                id            BIGSERIAL PRIMARY KEY,
                user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                reason        TEXT NOT NULL,
                task_id       BIGINT,
                clawback_usdt NUMERIC(14, 4) DEFAULT 0,
                note          TEXT,
                pardoned      BOOLEAN DEFAULT FALSE,
                created_at    TIMESTAMPTZ DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_warnings_user_date ON user_warnings_log (user_id, created_at DESC)",
            """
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
            )
            """,
            """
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
            )
            """,
            """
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
                ('sprint_miner_prizes_json', '{"1":{"type":"usdt","amount":2.5},"2":{"type":"usdt","amount":1.5},"3":{"type":"usdt","amount":1.0},"4":{"type":"tm","amount":250},"5":{"type":"tm","amount":200},"6":{"type":"tm","amount":150},"7":{"type":"tm","amount":150},"8":{"type":"tm","amount":100},"9":{"type":"tm","amount":100},"10":{"type":"tm","amount":100}}'),
                ('link_official_channel', ''),
                ('link_task_channel', ''),
                ('link_payouts_channel', ''),
                ('link_community_group', ''),
                ('link_support', ''),
                ('link_youtube', ''),
                ('link_twitter', ''),
                ('link_tiktok', ''),
                ('link_instagram', '')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase F-3 database migration verified.")
        except Exception as exc:
            logger.warning("Phase F-3 auto-migration skipped/failed: %s", exc)

    async def run_phase_pc1_migration(self) -> None:
        """Safely apply Phase PC-1 Admin Payout Command Center & xRocket Fee schema."""
        assert self.pool is not None
        statements = [
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS gross_amount NUMERIC(14, 4)",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS fee_amount NUMERIC(14, 4) DEFAULT 0",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS net_amount NUMERIC(14, 4)",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_by BIGINT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_by_name TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_mode TEXT DEFAULT 'manual'",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS reject_reason TEXT",
            "ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS processed_at TIMESTAMPTZ",
            "UPDATE withdrawals SET gross_amount = amount WHERE gross_amount IS NULL",
            "UPDATE withdrawals SET net_amount = GREATEST(0, COALESCE(gross_amount, amount) - COALESCE(fee_amount, 0)) WHERE net_amount IS NULL",
            "UPDATE withdrawals SET processed_at = COALESCE(paid_at, created_at) WHERE processed_at IS NULL AND status IN ('paid', 'approved', 'rejected')",
            "CREATE INDEX IF NOT EXISTS idx_withdrawals_status_created ON withdrawals (status, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_withdrawals_processed_by ON withdrawals (processed_by, status, processed_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_withdrawals_paid_date ON withdrawals (status, COALESCE(paid_at, processed_at, created_at) DESC)",
            """
            INSERT INTO settings (key, value) VALUES
                ('xrocket_fee_pct', '0'),
                ('xrocket_fee_fixed', '0'),
                ('payout_stats_timezone', 'UTC')
            ON CONFLICT (key) DO NOTHING
            """,
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase PC-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase PC-1 auto-migration skipped/failed: %s", exc)

    async def run_phase_ig1_migration(self) -> None:
        """Safely apply Phase G-1 Instagram (HikerAPI), Rate Limits & Task Detail Modal schema."""
        assert self.pool is not None
        statements = [
            """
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
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_user_instagram_username ON user_instagram_accounts (LOWER(username))",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS instruction_text TEXT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS instruction_image_url TEXT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS requires_screenshot BOOLEAN DEFAULT FALSE",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS countdown_seconds INT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS ig_media_pk TEXT",
            "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS ig_required_keyword TEXT",
            """
            INSERT INTO settings (key, value) VALUES
                ('instagram_enabled', 'false'),
                ('hikerapi_api_key', ''),
                ('instagram_min_followers', '0'),
                ('instagram_min_posts', '0'),
                ('social_bind_ttl_seconds', '900'),
                ('social_bind_verify_cooldown_seconds', '60'),
                ('task_submit_countdown_seconds', '30'),
                ('task_fail_cooldown_seconds', '120'),
                ('scrapecreators_api_key', ''),
                ('tiktok_provider', 'scrapecreators'),
                ('tiktok_min_followers', '0')
            ON CONFLICT (key) DO NOTHING
            """,
            "UPDATE settings SET value = 'scrapecreators' WHERE key = 'tiktok_provider'",
        ]
        try:
            async with self.pool.acquire() as conn:
                for sql in statements:
                    await conn.execute(sql)
            await self.invalidate_settings_cache()
            logger.info("Phase G-1 database migration verified.")
        except Exception as exc:
            logger.warning("Phase G-1 auto-migration skipped/failed: %s", exc)

    # ------------------------------------------------------------------
    # Phase G-1: Instagram Accounts Helpers
    # ------------------------------------------------------------------
    async def get_user_instagram_account(self, user_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM user_instagram_accounts WHERE user_id = $1",
            int(user_id),
        )
        return dict(row) if row else None

    async def get_instagram_account_by_ig_id(self, ig_user_id: str) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM user_instagram_accounts WHERE ig_user_id = $1",
            str(ig_user_id),
        )
        return dict(row) if row else None

    async def upsert_user_instagram_account(
        self,
        user_id: int,
        ig_user_id: str,
        username: str,
        full_name: Optional[str] = None,
        follower_count: int = 0,
        following_count: int = 0,
        media_count: int = 0,
        is_private: bool = False,
        is_verified: bool = False,
        profile_pic_url: Optional[str] = None,
    ) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            INSERT INTO user_instagram_accounts (
                user_id, ig_user_id, username, full_name,
                follower_count, following_count, media_count,
                is_private, is_verified, profile_pic_url,
                verified_at, last_synced_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NOW(), NOW())
            ON CONFLICT (user_id) DO UPDATE SET
                ig_user_id = EXCLUDED.ig_user_id,
                username = EXCLUDED.username,
                full_name = EXCLUDED.full_name,
                follower_count = EXCLUDED.follower_count,
                following_count = EXCLUDED.following_count,
                media_count = EXCLUDED.media_count,
                is_private = EXCLUDED.is_private,
                is_verified = EXCLUDED.is_verified,
                profile_pic_url = EXCLUDED.profile_pic_url,
                last_synced_at = NOW()
            RETURNING *
            """,
            int(user_id),
            str(ig_user_id),
            username.strip().lstrip("@").lower(),
            full_name,
            int(follower_count or 0),
            int(following_count or 0),
            int(media_count or 0),
            bool(is_private),
            bool(is_verified),
            profile_pic_url,
        )
        return dict(row)

    async def count_instagram_accounts(self) -> int:
        assert self.pool is not None
        val = await self.pool.fetchval("SELECT COUNT(*)::INT FROM user_instagram_accounts")
        return int(val or 0)

    async def count_tiktok_accounts(self) -> int:
        assert self.pool is not None
        val = await self.pool.fetchval("SELECT COUNT(*)::INT FROM user_tiktok_accounts")
        return int(val or 0)

    async def set_task_ig_media_pk(self, task_id: int, media_pk: str) -> None:
        assert self.pool is not None
        await self.pool.execute(
            "UPDATE tasks SET ig_media_pk = $2 WHERE id = $1",
            int(task_id),
            str(media_pk),
        )

    async def close(self) -> None:
        set_realtime_redis(None)
        if self.pool:
            await self.pool.close()
        if self.redis:
            await self.redis.aclose()

    # ------------------------------------------------------------------
    # Settings (Redis-cached)
    # ------------------------------------------------------------------
    async def get_all_settings(self) -> dict[str, str]:
        if self.redis:
            try:
                cached = await self.redis.get(SETTINGS_CACHE_KEY)
                if cached:
                    return {**DEFAULT_SETTINGS, **json.loads(cached)}
            except Exception:
                pass

        assert self.pool is not None
        rows = await self.pool.fetch("SELECT key, value FROM settings")
        result = {**DEFAULT_SETTINGS, **{r["key"]: r["value"] for r in rows}}

        if self.redis:
            try:
                await self.redis.setex(SETTINGS_CACHE_KEY, CACHE_TTL_SECONDS, json.dumps(result))
            except Exception:
                pass
        return result

    async def get_setting(self, key: str, default: str = "") -> str:
        settings = await self.get_all_settings()
        return settings.get(key, default)

    async def set_setting(self, key: str, value: str) -> None:
        assert self.pool is not None
        await self.pool.execute(
            """
            INSERT INTO settings (key, value) VALUES ($1, $2)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """,
            key,
            value,
        )
        await self.invalidate_settings_cache()

    async def invalidate_settings_cache(self) -> None:
        if self.redis:
            try:
                await self.redis.delete(SETTINGS_CACHE_KEY)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Force-Join Channels (Redis-cached)
    # ------------------------------------------------------------------
    async def get_active_force_channels(self) -> list[dict[str, Any]]:
        if self.redis:
            try:
                cached = await self.redis.get(CHANNELS_CACHE_KEY)
                if cached:
                    return json.loads(cached)
            except Exception:
                pass

        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT id, chat_id, title, invite_link, is_active
            FROM force_channels
            WHERE is_active = TRUE
            ORDER BY id ASC
            """
        )
        channels = [dict(r) for r in rows]

        if self.redis:
            try:
                await self.redis.setex(CHANNELS_CACHE_KEY, CACHE_TTL_SECONDS, json.dumps(channels))
            except Exception:
                pass
        return channels

    async def invalidate_force_channels_cache(self) -> None:
        if self.redis:
            try:
                await self.redis.delete(CHANNELS_CACHE_KEY)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    async def get_user(self, user_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
        return dict(row) if row else None

    async def register_or_update_user(
        self,
        user_id: int,
        username: Optional[str],
        full_name: str,
        referrer_id: Optional[int] = None,
    ) -> tuple[dict[str, Any], bool]:
        """
        Insert a new user (applying valid referrer_id only on first registration)
        or update username/full_name for an existing user.
        Returns (user_dict, is_new_user).
        """
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            existing = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
            if existing:
                updated = await conn.fetchrow(
                    """
                    UPDATE users
                    SET username = $2, full_name = $3
                    WHERE user_id = $1
                    RETURNING *
                    """,
                    user_id,
                    username,
                    full_name,
                )
                return dict(updated), False

            # Validate referrer: ignore self-referral and non-existent referrers
            valid_referrer: Optional[int] = None
            if referrer_id and referrer_id != user_id:
                exists = await conn.fetchval(
                    "SELECT 1 FROM users WHERE user_id = $1", referrer_id
                )
                if exists:
                    valid_referrer = referrer_id

            created = await conn.fetchrow(
                """
                INSERT INTO users (user_id, username, full_name, referrer_id)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (user_id) DO UPDATE
                    SET username = EXCLUDED.username,
                        full_name = EXCLUDED.full_name
                RETURNING *
                """,
                user_id,
                username,
                full_name,
                valid_referrer,
            )
            return dict(created), True

    async def set_force_join_passed(self, user_id: int, passed: bool = True) -> None:
        assert self.pool is not None
        await self.pool.execute(
            "UPDATE users SET force_join_passed = $2 WHERE user_id = $1",
            user_id,
            passed,
        )

    async def mark_user_terms_accepted(self, user_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            """
            UPDATE users
            SET terms_accepted = TRUE,
                terms_accepted_at = COALESCE(terms_accepted_at, NOW())
            WHERE user_id = $1
            """,
            user_id,
        )
        return res.endswith("1") or "UPDATE 1" in res

    async def get_referral_stats(self, user_id: int) -> dict[str, int]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                COUNT(*)::INT AS raw_total,
                COUNT(*) FILTER (WHERE referral_credited = TRUE)::INT AS credited_referrals
            FROM users
            WHERE referrer_id = $1
            """,
            user_id,
        )
        raw_total = int(row["raw_total"] or 0) if row else 0
        credited = int(row["credited_referrals"] or 0) if row else 0
        return {
            "total_referrals": max(raw_total, credited),
            "credited_referrals": credited,
        }

    # ------------------------------------------------------------------
    # Configurable Referral Engine
    # ------------------------------------------------------------------
    async def try_credit_referral(self, user_id: int, bot: Bot) -> bool:
        """
        Evaluate ref_condition ('JOIN_ONLY', 'TASK_ONLY', 'BOTH') for user_id.
        If eligible and not yet credited, atomically credit ref_reward USDT to the
        referrer, mark referral_credited = TRUE, and notify the referrer via DM.
        """
        assert self.pool is not None
        user = await self.get_user(user_id)
        if not user or not user["referrer_id"] or user["referral_credited"]:
            return False

        settings = await self.get_all_settings()

        # Simple Referral mode guard (allows disabling fixed per-referral bonus independently)
        if settings.get("simple_ref_enabled", "true").lower() != "true":
            return False

        # Strict IP Verification guard: block referral reward if unverified or duplicate IP
        # (whitelisted accounts override prior duplicate IP flag)
        trust_status = (user.get("trust_status") or "organic").lower()
        if settings.get("ip_verify_enabled", "true").lower() == "true":
            if not user.get("ip_verified") or (user.get("ip_is_duplicate") and trust_status != "whitelisted"):
                return False

        # Multi-Layer Anti-Fraud duplicate & self-referral guard
        try:
            from antifraud_service import should_block_referral_bonus

            blocked, block_reason = await should_block_referral_bonus(
                self, user_id, int(user["referrer_id"])
            )
            if blocked:
                await self.pool.execute(
                    """
                    UPDATE users
                    SET referral_blocked_reason = COALESCE(referral_blocked_reason, $2)
                    WHERE user_id = $1
                    """,
                    user_id,
                    block_reason or "antifraud_duplicate",
                )
                logger.info(
                    "Blocked simple referral credit for referee=%s (referrer=%s): %s",
                    user_id,
                    user["referrer_id"],
                    block_reason,
                )
                return False
        except Exception as exc:
            logger.debug("Anti-fraud referral check skipped for %s: %s", user_id, exc)

        condition = settings.get("ref_condition", "BOTH").upper()
        reward = Decimal(settings.get("ref_reward", "0.05"))

        join_ok = bool(user["force_join_passed"])
        task_ok = int(user["tasks_completed_count"]) >= 1

        if condition == "JOIN_ONLY":
            eligible = join_ok
        elif condition == "TASK_ONLY":
            eligible = task_ok
        else:  # BOTH (default)
            eligible = join_ok and task_ok

        if not eligible:
            return False

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                # Atomic guard prevents race-condition double crediting
                row = await conn.fetchrow(
                    """
                    UPDATE users
                    SET referral_credited = TRUE
                    WHERE user_id = $1
                      AND referral_credited = FALSE
                      AND referrer_id IS NOT NULL
                    RETURNING referrer_id, full_name, username
                    """,
                    user_id,
                )
                if not row:
                    return False

                referrer_id: int = row["referrer_id"]
                new_balance = await conn.fetchval(
                    """
                    UPDATE users
                    SET balance = balance + $2,
                        total_earned = total_earned + $2
                    WHERE user_id = $1
                    RETURNING balance
                    """,
                    referrer_id,
                    reward,
                )

        # Publish real-time balance update for Mini App clients (best-effort)
        try:
            await publish_user_event(
                referrer_id,
                "balance_updated",
                {
                    "balance": float(Decimal(new_balance)),
                    "reason": "referral",
                    "amount": float(reward),
                },
            )
        except Exception as exc:
            logger.debug("Could not publish referral realtime event for %s: %s", referrer_id, exc)

        # Notify referrer via DM (best-effort)
        referred_label = (
            f"@{row['username']}"
            if row["username"]
            else escape(row["full_name"] or str(user_id))
        )
        try:
            await bot.send_message(
                chat_id=referrer_id,
                text=(
                    f"{e('gift', '🎉')} <b>Referral Reward Credited!</b>\n\n"
                    f"Your referral <b>{referred_label}</b> completed the requirements.\n"
                    f"{e('usdt', '💵')} Earned: <b>+{reward:.4f} USDT</b>\n"
                    f"{e('wallet', '💰')} New Balance: <b>{Decimal(new_balance):.4f} USDT</b>"
                ),
            )
        except Exception as exc:
            logger.debug("Could not DM referrer %s: %s", referrer_id, exc)

        return True

    # ------------------------------------------------------------------
    # Tasks & User Tasks (Phase 2)
    # ------------------------------------------------------------------
    async def get_available_tasks_for_user(
        self,
        user_id: int,
        include_x: bool = True,
        include_tiktok: bool = True,
        device_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        settings = await self.get_all_settings()
        af_enabled = settings.get("antifraud_enabled", "true").lower() == "true"
        one_claim_per_device = (
            af_enabled
            and settings.get("antifraud_one_claim_per_device", "true").lower() == "true"
        )

        is_duplicate_user = False
        eff_device_id = (device_id or "").strip() or None
        if af_enabled:
            u_row = await self.pool.fetchrow(
                "SELECT COALESCE(trust_status, 'organic') AS trust_status, primary_device_id FROM users WHERE user_id = $1",
                int(user_id),
            )
            if u_row:
                is_duplicate_user = (u_row["trust_status"] or "organic").lower() == "duplicate"
                if not eff_device_id and u_row["primary_device_id"]:
                    eff_device_id = str(u_row["primary_device_id"]).strip() or None

        rows = await self.pool.fetch(
            """
            SELECT t.id, t.chat_id, t.title, t.invite_link, t.reward,
                   t.stay_hours, t.max_users, t.current_users, t.is_active,
                   COALESCE(t.allow_duplicates, FALSE) AS allow_duplicates,
                   COALESCE(t.platform, 'telegram') AS platform,
                   COALESCE(t.task_type, 'tg_join') AS task_type,
                   t.target_x_handle,
                   t.target_tweet_id,
                   t.target_tt_handle,
                   t.target_tt_sec_uid,
                   t.target_tt_video_id,
                   COALESCE(t.min_followers, 0) AS min_followers,
                   COALESCE(t.min_account_age_days, 0) AS min_account_age_days,
                   COALESCE(t.min_likes, 0) AS min_likes,
                   COALESCE(t.min_videos, 0) AS min_videos
            FROM tasks t
            WHERE t.is_active = TRUE
              AND (
                  COALESCE(t.platform, 'telegram') = 'telegram'
                  OR ($2::BOOLEAN AND COALESCE(t.platform, 'telegram') = 'twitter')
                  OR ($3::BOOLEAN AND COALESCE(t.platform, 'telegram') = 'tiktok')
              )
              AND (t.max_users = 0 OR t.current_users < t.max_users)
              AND (
                  NOT $4::BOOLEAN
                  OR COALESCE(t.allow_duplicates, FALSE) = TRUE
              )
              AND (
                  NOT $5::BOOLEAN
                  OR $6::TEXT IS NULL
                  OR COALESCE(t.allow_duplicates, FALSE) = TRUE
                  OR NOT EXISTS (
                      SELECT 1 FROM task_device_claims tdc
                      WHERE tdc.task_id = t.id
                        AND tdc.device_id = $6::TEXT
                  )
              )
              AND NOT EXISTS (
                  SELECT 1 FROM user_tasks ut
                  WHERE ut.user_id = $1 AND ut.task_id = t.id
              )
            ORDER BY t.id ASC
            """,
            user_id,
            include_x,
            include_tiktok,
            is_duplicate_user,
            one_claim_per_device,
            eff_device_id,
        )
        return [dict(r) for r in rows]

    async def get_task_by_id(self, task_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow("SELECT * FROM tasks WHERE id = $1", task_id)
        return dict(row) if row else None

    async def complete_task_atomic(
        self, user_id: int, task_id: int
    ) -> Optional[dict[str, Any]]:
        """
        Atomically verify capacity, insert unique user_tasks record
        ('completed_safe' if stay_hours == 0 else 'monitoring'),
        increment tasks.current_users, and credit reward to users.balance & total_earned.
        Returns completion details or None if already attempted / full / inactive.
        """
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                task = await conn.fetchrow(
                    """
                    SELECT id, chat_id, title, reward, stay_hours, max_users, current_users,
                           channel_message_id, client_order_id,
                           COALESCE(platform, 'telegram') AS platform,
                           COALESCE(task_type, 'tg_join') AS task_type,
                           target_x_handle,
                           target_tweet_id,
                           COALESCE(min_followers, 0) AS min_followers,
                           COALESCE(min_account_age_days, 0) AS min_account_age_days
                    FROM tasks
                    WHERE id = $1 AND is_active = TRUE
                    FOR UPDATE
                    """,
                    task_id,
                )
                if not task:
                    return None
                if task["max_users"] > 0 and task["current_users"] >= task["max_users"]:
                    return None

                stay_hours = int(task["stay_hours"] or 0)
                initial_status = "completed_safe" if stay_hours <= 0 else "monitoring"

                base_reward = Decimal(task["reward"])
                boost_row = await conn.fetchrow(
                    """
                    SELECT COALESCE(boost_pct, 0) AS boost_pct,
                           (boost_expires_at IS NOT NULL AND boost_expires_at > NOW()) AS boost_active
                    FROM users
                    WHERE user_id = $1
                    """,
                    user_id,
                )
                active_boost_pct = (
                    int(boost_row["boost_pct"])
                    if (boost_row and boost_row["boost_active"] and int(boost_row["boost_pct"] or 0) > 0)
                    else 0
                )
                if active_boost_pct > 0:
                    effective_reward = (
                        base_reward * (Decimal("100") + Decimal(active_boost_pct)) / Decimal("100")
                    ).quantize(Decimal("0.0001"))
                else:
                    effective_reward = base_reward

                ut_row = await conn.fetchrow(
                    """
                    INSERT INTO user_tasks (user_id, task_id, reward_paid, status, joined_at, expires_at)
                    VALUES (
                        $1,
                        $2,
                        $3,
                        $4,
                        NOW(),
                        NOW() + ($5 * INTERVAL '1 hour')
                    )
                    ON CONFLICT (user_id, task_id) DO NOTHING
                    RETURNING id, status, joined_at, expires_at, reward_paid
                    """,
                    user_id,
                    task_id,
                    effective_reward,
                    initial_status,
                    max(0, stay_hours),
                )
                if not ut_row:
                    return None

                new_current = await conn.fetchval(
                    "UPDATE tasks SET current_users = current_users + 1 WHERE id = $1 RETURNING current_users",
                    task_id,
                )

                new_balance = await conn.fetchval(
                    """
                    UPDATE users
                    SET balance = balance + $2,
                        total_earned = total_earned + $2,
                        tasks_completed_count = tasks_completed_count + 1
                    WHERE user_id = $1
                    RETURNING balance
                    """,
                    user_id,
                    effective_reward,
                )

                return {
                    "user_task_id": ut_row["id"],
                    "id": task["id"],
                    "task_id": task["id"],
                    "title": task["title"],
                    "platform": task["platform"],
                    "task_type": task["task_type"],
                    "target_x_handle": task["target_x_handle"],
                    "target_tweet_id": task["target_tweet_id"],
                    "min_followers": int(task["min_followers"]),
                    "min_account_age_days": int(task["min_account_age_days"]),
                    "status": ut_row["status"],
                    "reward": effective_reward,
                    "base_reward": base_reward,
                    "boost_pct": active_boost_pct,
                    "boost_note": f"⚡ +{active_boost_pct}% TM Boost" if active_boost_pct > 0 else "",
                    "stay_hours": stay_hours,
                    "max_users": int(task["max_users"]),
                    "current_users": int(new_current),
                    "channel_message_id": task["channel_message_id"],
                    "client_order_id": task["client_order_id"],
                    "expires_at": ut_row["expires_at"],
                    "new_balance": Decimal(new_balance),
                }

    async def get_active_monitored_tasks(self, user_id: int) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT ut.id AS user_task_id, ut.task_id, ut.reward_paid,
                   ut.joined_at, ut.expires_at,
                   t.title, t.invite_link, t.stay_hours,
                   COALESCE(t.platform, 'telegram') AS platform,
                   COALESCE(t.task_type, 'tg_join') AS task_type
            FROM user_tasks ut
            JOIN tasks t ON t.id = ut.task_id
            WHERE ut.user_id = $1
              AND ut.status = 'monitoring'
              AND ut.expires_at > NOW()
            ORDER BY ut.expires_at ASC
            """,
            user_id,
        )
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Leave Monitoring Engine Queries (Phase 2)
    # ------------------------------------------------------------------
    async def get_monitoring_record_by_user_and_chat(
        self, user_id: int, chat_id: str, chat_username: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT ut.id AS user_task_id, ut.user_id, ut.task_id,
                   ut.reward_paid, ut.expires_at,
                   t.chat_id, t.title
            FROM user_tasks ut
            JOIN tasks t ON t.id = ut.task_id
            WHERE ut.user_id = $1
              AND ut.status = 'monitoring'
              AND (
                  t.chat_id = $2
                  OR ($3::TEXT IS NOT NULL AND LOWER(t.chat_id) = LOWER($3))
              )
            LIMIT 1
            """,
            user_id,
            chat_id,
            chat_username,
        )
        return dict(row) if row else None

    async def mark_user_task_completed_safe(self, user_task_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            """
            UPDATE user_tasks
            SET status = 'completed_safe'
            WHERE id = $1 AND status = 'monitoring'
            """,
            user_task_id,
        )
        return res.endswith("1")

    async def finalize_expired_user_tasks(self) -> int:
        rows = await self.finalize_expired_user_tasks_returning()
        return len(rows)

    async def finalize_expired_user_tasks_returning(self) -> list[dict[str, Any]]:
        """Auto-finalize expired Telegram monitoring tasks only (X tasks are verified once at expiry)."""
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            UPDATE user_tasks ut
            SET status = 'completed_safe'
            FROM tasks t
            WHERE ut.task_id = t.id
              AND ut.status = 'monitoring'
              AND ut.expires_at <= NOW()
              AND COALESCE(t.platform, 'telegram') = 'telegram'
            RETURNING ut.id AS user_task_id, ut.user_id, ut.task_id
            """
        )
        return [dict(r) for r in rows]

    async def get_all_monitoring_records(self) -> list[dict[str, Any]]:
        """Return active Telegram monitoring records for the 10-minute Telegram getChatMember sweeper."""
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT ut.id AS user_task_id, ut.user_id, ut.task_id,
                   ut.reward_paid, ut.expires_at,
                   t.chat_id, t.title
            FROM user_tasks ut
            JOIN tasks t ON t.id = ut.task_id
            WHERE ut.status = 'monitoring'
              AND ut.expires_at > NOW()
              AND COALESCE(t.platform, 'telegram') = 'telegram'
            ORDER BY ut.expires_at ASC
            """
        )
        return [dict(r) for r in rows]

    async def get_expired_x_monitoring_records(self) -> list[dict[str, Any]]:
        """Return expired X (Twitter) monitoring records ready for their single end-of-stay verification."""
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT ut.id AS user_task_id, ut.user_id, ut.task_id,
                   ut.reward_paid, ut.expires_at,
                   t.title,
                   COALESCE(t.task_type, 'x_follow') AS task_type,
                   t.target_x_handle,
                   t.target_tweet_id,
                   ux.x_username,
                   ux.x_user_id
            FROM user_tasks ut
            JOIN tasks t ON t.id = ut.task_id
            LEFT JOIN user_x_accounts ux ON ux.user_id = ut.user_id
            WHERE ut.status = 'monitoring'
              AND ut.expires_at <= NOW()
              AND COALESCE(t.platform, 'telegram') = 'twitter'
            ORDER BY ut.expires_at ASC
            """
        )
        return [dict(r) for r in rows]

    async def get_expired_tiktok_monitoring_records(self) -> list[dict[str, Any]]:
        """Return expired TikTok monitoring records ready for their single end-of-stay verification."""
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT ut.id AS user_task_id, ut.user_id, ut.task_id,
                   ut.reward_paid, ut.expires_at,
                   t.title,
                   COALESCE(t.task_type, 'tt_follow') AS task_type,
                   t.target_tt_handle,
                   t.target_tt_sec_uid,
                   t.target_tt_video_id,
                   utt.tt_user_id,
                   utt.tt_sec_uid,
                   utt.tt_username,
                   COALESCE(utt.is_private, FALSE) AS is_private
            FROM user_tasks ut
            JOIN tasks t ON t.id = ut.task_id
            LEFT JOIN user_tiktok_accounts utt ON utt.user_id = ut.user_id
            WHERE ut.status = 'monitoring'
              AND ut.expires_at <= NOW()
              AND COALESCE(t.platform, 'telegram') = 'tiktok'
            ORDER BY ut.expires_at ASC
            """
        )
        return [dict(r) for r in rows]

    async def penalize_user_task_atomic(
        self, user_task_id: int, max_warnings_ban: int
    ) -> Optional[dict[str, Any]]:
        """
        Atomically mark user_task as 'penalized', deduct reward_paid from users.balance
        (allowing negative balance so abusers cannot dodge deduction), increment warnings_count,
        and auto-ban if warnings_count >= max_warnings_ban.
        """
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                ut_row = await conn.fetchrow(
                    """
                    UPDATE user_tasks
                    SET status = 'penalized'
                    WHERE id = $1 AND status = 'monitoring'
                    RETURNING user_id, task_id, reward_paid
                    """,
                    user_task_id,
                )
                if not ut_row:
                    return None

                user_row = await conn.fetchrow(
                    """
                    UPDATE users
                    SET balance = balance - $2,
                        warnings_count = warnings_count + 1,
                        is_banned = is_banned OR (warnings_count + 1 >= $3)
                    WHERE user_id = $1
                    RETURNING balance, warnings_count, is_banned
                    """,
                    ut_row["user_id"],
                    ut_row["reward_paid"],
                    max_warnings_ban,
                )
                if not user_row:
                    return None

                return {
                    "user_id": ut_row["user_id"],
                    "task_id": ut_row["task_id"],
                    "reward_paid": Decimal(ut_row["reward_paid"]),
                    "new_balance": Decimal(user_row["balance"]),
                    "warnings_count": int(user_row["warnings_count"]),
                    "is_banned": bool(user_row["is_banned"]),
                }

    # ------------------------------------------------------------------
    # Withdrawals (Phase 3 + Phase P-1 Multi-Payment)
    # ------------------------------------------------------------------
    async def set_user_wallet(self, user_id: int, wallet_bep20: str) -> None:
        assert self.pool is not None
        await self.pool.execute(
            "UPDATE users SET wallet_bep20 = $2 WHERE user_id = $1",
            user_id,
            wallet_bep20,
        )

    async def set_user_binance_uid(self, user_id: int, binance_uid: str) -> None:
        assert self.pool is not None
        await self.pool.execute(
            "UPDATE users SET binance_uid = $2 WHERE user_id = $1",
            user_id,
            binance_uid,
        )

    async def set_user_payout_destination(
        self, user_id: int, method: str, destination: str
    ) -> None:
        if method == "binance_uid":
            await self.set_user_binance_uid(user_id, destination)
        else:
            await self.set_user_wallet(user_id, destination)

    async def get_user_withdrawals(self, user_id: int, limit: int = 5) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT id, amount,
                   COALESCE(gross_amount, amount) AS gross_amount,
                   COALESCE(payment_method, 'bep20') AS payment_method,
                   COALESCE(fee_amount, 0) AS fee_amount,
                   COALESCE(net_amount, amount) AS net_amount,
                   COALESCE(provider, 'manual') AS provider,
                   external_payout_id, client_payout_id,
                   provider_status, provider_error, reject_reason,
                   wallet_bep20, status, tx_hash, created_at, processed_at, paid_at
            FROM withdrawals
            WHERE user_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            user_id,
            limit,
        )
        return [dict(r) for r in rows]

    async def create_withdrawal_atomic(
        self,
        user_id: int,
        amount: Decimal,
        wallet_bep20: str,
        payment_method: str = "bep20",
        fee_amount: Decimal = Decimal("0"),
        net_amount: Optional[Decimal] = None,
        provider: str = "manual",
        client_payout_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Atomically verify balance, deduct full gross USDT, and insert a pending withdrawal."""
        assert self.pool is not None
        effective_net = net_amount if net_amount is not None else (amount - fee_amount)
        method_clean = (payment_method or "bep20").strip().lower()
        provider_clean = (provider or ("xrocket" if method_clean == "xrocket" else "manual")).strip().lower()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                user = await conn.fetchrow(
                    """
                    SELECT balance, total_earned, warnings_count, is_banned, username, full_name,
                           COALESCE(trust_status, 'organic') AS trust_status
                    FROM users
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    user_id,
                )
                if not user or user["is_banned"] or Decimal(user["balance"]) < amount:
                    return None

                new_balance = await conn.fetchval(
                    "UPDATE users SET balance = balance - $2 WHERE user_id = $1 RETURNING balance",
                    user_id,
                    amount,
                )
                wd = await conn.fetchrow(
                    """
                    INSERT INTO withdrawals (
                        user_id, amount, gross_amount, wallet_bep20, payment_method, fee_amount, net_amount,
                        provider, client_payout_id, status
                    )
                    VALUES ($1, $2, $2, $3, $4, $5, $6, $7, $8, 'pending')
                    RETURNING id, user_id, amount,
                              COALESCE(gross_amount, amount) AS gross_amount,
                              wallet_bep20,
                              COALESCE(payment_method, 'bep20') AS payment_method,
                              COALESCE(fee_amount, 0) AS fee_amount,
                              COALESCE(net_amount, amount) AS net_amount,
                              COALESCE(provider, 'manual') AS provider,
                              external_payout_id, client_payout_id,
                              provider_status, provider_error, reject_reason,
                              status, tx_hash, created_at, processed_at, paid_at
                    """,
                    user_id,
                    amount,
                    wallet_bep20,
                    method_clean,
                    fee_amount,
                    effective_net,
                    provider_clean,
                    client_payout_id,
                )
                wd_dict = dict(wd)
                if provider_clean == "xrocket" and not wd_dict.get("client_payout_id"):
                    cpid = f"tm_wd_{wd_dict['id']}"
                    await conn.execute(
                        "UPDATE withdrawals SET client_payout_id = $2 WHERE id = $1",
                        wd_dict["id"],
                        cpid,
                    )
                    wd_dict["client_payout_id"] = cpid

                return {
                    **wd_dict,
                    "new_balance": Decimal(new_balance),
                    "total_earned": Decimal(user["total_earned"]),
                    "warnings_count": int(user["warnings_count"]),
                    "username": user["username"],
                    "full_name": user["full_name"],
                    "trust_status": user["trust_status"],
                }

    async def get_withdrawal_by_id(self, wd_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT w.*, u.username, u.full_name, u.balance, u.total_earned, u.warnings_count,
                   COALESCE(u.trust_status, 'organic') AS trust_status
            FROM withdrawals w
            JOIN users u ON u.user_id = w.user_id
            WHERE w.id = $1
            """,
            wd_id,
        )
        return dict(row) if row else None

    async def get_withdrawal_by_payout_ref(
        self,
        client_payout_id: Optional[str] = None,
        external_payout_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Look up a withdrawal by xRocket client_payout_id or external_payout_id."""
        assert self.pool is not None
        cpid = (client_payout_id or "").strip() or None
        epid = (external_payout_id or "").strip() or None
        if not cpid and not epid:
            return None
        row = await self.pool.fetchrow(
            """
            SELECT w.*, u.username, u.full_name, u.balance, u.total_earned, u.warnings_count,
                   COALESCE(u.trust_status, 'organic') AS trust_status
            FROM withdrawals w
            JOIN users u ON u.user_id = w.user_id
            WHERE ($1::TEXT IS NOT NULL AND w.client_payout_id = $1)
               OR ($2::TEXT IS NOT NULL AND w.external_payout_id = $2)
            LIMIT 1
            """,
            cpid,
            epid,
        )
        return dict(row) if row else None

    async def mark_withdrawal_processing(
        self,
        wd_id: int,
        provider: str = "xrocket",
        external_payout_id: Optional[str] = None,
        client_payout_id: Optional[str] = None,
        provider_status: str = "processing",
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE withdrawals
            SET status = 'processing',
                provider = $2,
                external_payout_id = COALESCE($3, external_payout_id),
                client_payout_id = COALESCE($4, client_payout_id),
                provider_status = $5,
                provider_error = NULL
            WHERE id = $1 AND status IN ('pending', 'processing')
            RETURNING *
            """,
            wd_id,
            provider,
            external_payout_id,
            client_payout_id,
            provider_status,
        )
        return dict(row) if row else None

    @staticmethod
    def _safe_tz_name(tz_name: Optional[str]) -> str:
        raw = (tz_name or "UTC").strip() or "UTC"
        try:
            ZoneInfo(raw)
            return raw
        except Exception:
            return "UTC"

    async def mark_withdrawal_paid_atomic(
        self,
        wd_id: int,
        provider: str = "xrocket",
        external_payout_id: Optional[str] = None,
        client_payout_id: Optional[str] = None,
        provider_status: str = "succeeded",
        processed_by: Optional[int] = None,
        processed_by_name: Optional[str] = None,
        processed_mode: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Idempotently transition a pending/processing withdrawal to paid."""
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE withdrawals
            SET status = 'paid',
                provider = $2,
                external_payout_id = COALESCE($3, external_payout_id),
                client_payout_id = COALESCE($4, client_payout_id),
                provider_status = $5,
                provider_error = NULL,
                tx_hash = COALESCE(tx_hash, $3, $4),
                processed_by = COALESCE($6, processed_by),
                processed_by_name = COALESCE($7, processed_by_name),
                processed_mode = COALESCE($8, processed_mode),
                paid_at = NOW(),
                processed_at = NOW()
            WHERE id = $1 AND status IN ('pending', 'processing')
            RETURNING *
            """,
            wd_id,
            provider,
            external_payout_id,
            client_payout_id,
            provider_status,
            processed_by,
            processed_by_name,
            processed_mode,
        )
        return dict(row) if row else None

    async def record_withdrawal_provider_error(
        self,
        wd_id: int,
        error_msg: str,
        provider_status: str = "error",
        keep_status: str = "pending",
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        safe_status = keep_status if keep_status in ("pending", "processing") else "pending"
        row = await self.pool.fetchrow(
            """
            UPDATE withdrawals
            SET status = $2,
                provider_status = $3,
                provider_error = $4
            WHERE id = $1 AND status IN ('pending', 'processing')
            RETURNING *
            """,
            wd_id,
            safe_status,
            provider_status,
            (error_msg or "")[:500],
        )
        return dict(row) if row else None

    async def reject_withdrawal_and_refund_atomic(
        self,
        wd_id: int,
        provider_status: Optional[str] = None,
        provider_error: Optional[str] = None,
        reject_reason: Optional[str] = None,
        processed_by: Optional[int] = None,
        processed_by_name: Optional[str] = None,
        processed_mode: str = "admin_reject",
    ) -> Optional[dict[str, Any]]:
        """
        Atomically lock withdrawal row (FOR UPDATE), verify pending/processing,
        mark rejected with audit metadata, and refund COALESCE(gross_amount, amount) to users.balance.
        Protected by acquire_lock + PostgreSQL FOR UPDATE so double-taps can NEVER double-refund.
        """
        assert self.pool is not None
        lock_key = f"wd_reject:{wd_id}"
        acquired = await self.acquire_lock(lock_key, ttl=15)
        if not acquired:
            return None
        try:
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    existing = await conn.fetchrow(
                        "SELECT * FROM withdrawals WHERE id = $1 FOR UPDATE",
                        wd_id,
                    )
                    if not existing or str(existing["status"] or "").lower() not in ("pending", "processing"):
                        return None

                    refund_amount = Decimal(
                        existing["gross_amount"]
                        if existing.get("gross_amount") is not None
                        else existing["amount"]
                    )
                    reason_clean = (reject_reason or "").strip()[:500] or None
                    wd = await conn.fetchrow(
                        """
                        UPDATE withdrawals
                        SET status = 'rejected',
                            reject_reason = COALESCE($2, reject_reason),
                            processed_by = COALESCE($3, processed_by),
                            processed_by_name = COALESCE($4, processed_by_name),
                            processed_mode = COALESCE($5, processed_mode),
                            provider_status = COALESCE($6, provider_status),
                            provider_error = COALESCE($7, provider_error),
                            processed_at = NOW()
                        WHERE id = $1 AND status IN ('pending', 'processing')
                        RETURNING *
                        """,
                        wd_id,
                        reason_clean,
                        processed_by,
                        processed_by_name,
                        processed_mode,
                        provider_status,
                        (provider_error[:500] if provider_error else None),
                    )
                    if not wd:
                        return None

                    new_balance = await conn.fetchval(
                        "UPDATE users SET balance = balance + $2 WHERE user_id = $1 RETURNING balance",
                        wd["user_id"],
                        refund_amount,
                    )
                    return {
                        **dict(wd),
                        "new_balance": Decimal(new_balance),
                        "refunded_amount": refund_amount,
                    }
        finally:
            await self.release_lock(lock_key)

    async def get_pending_withdrawals(self) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT w.*, u.username, u.full_name, u.balance, u.total_earned, u.warnings_count,
                   COALESCE(u.trust_status, 'organic') AS trust_status
            FROM withdrawals w
            JOIN users u ON u.user_id = w.user_id
            WHERE w.status = 'pending'
            ORDER BY w.created_at ASC
            """
        )
        return [dict(r) for r in rows]

    async def approve_withdrawal_atomic(
        self,
        wd_id: int,
        tx_hash: Optional[str] = None,
        processed_by: Optional[int] = None,
        processed_by_name: Optional[str] = None,
        processed_mode: str = "admin_manual",
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        lock_key = f"wd_approve:{wd_id}"
        acquired = await self.acquire_lock(lock_key, ttl=15)
        if not acquired:
            return None
        try:
            row = await self.pool.fetchrow(
                """
                UPDATE withdrawals
                SET status = 'paid',
                    tx_hash = COALESCE($2, tx_hash),
                    processed_by = COALESCE($3, processed_by),
                    processed_by_name = COALESCE($4, processed_by_name),
                    processed_mode = COALESCE($5, processed_mode),
                    paid_at = NOW(),
                    processed_at = NOW()
                WHERE id = $1 AND status = 'pending'
                RETURNING *
                """,
                wd_id,
                tx_hash,
                processed_by,
                processed_by_name,
                processed_mode,
            )
            return dict(row) if row else None
        finally:
            await self.release_lock(lock_key)

    async def reject_withdrawal_atomic(
        self,
        wd_id: int,
        reject_reason: Optional[str] = None,
        processed_by: Optional[int] = None,
        processed_by_name: Optional[str] = None,
        processed_mode: str = "admin_reject",
    ) -> Optional[dict[str, Any]]:
        """Atomically reject pending withdrawal and refund USDT back to users.balance."""
        return await self.reject_withdrawal_and_refund_atomic(
            wd_id=wd_id,
            reject_reason=reject_reason,
            processed_by=processed_by,
            processed_by_name=processed_by_name,
            processed_mode=processed_mode,
        )

    # ------------------------------------------------------------------
    # Phase PC-1: Admin Payout Command Center Queries
    # ------------------------------------------------------------------
    async def query_withdrawals_paginated(
        self,
        status: str = "pending",
        method: str = "all",
        trust: str = "all",
        days: int = 0,
        search_query: Optional[str] = None,
        page: int = 1,
        per_page: int = 1,
        tz_name: str = "UTC",
    ) -> dict[str, Any]:
        """Paginated withdrawal query with status, method, trust, date, and search filters."""
        assert self.pool is not None
        tz = self._safe_tz_name(tz_name)
        st = (status or "pending").strip().lower()
        m = (method or "all").strip().lower()
        tr = (trust or "all").strip().lower()
        per_p = max(1, min(int(per_page or 1), 50))
        req_page = max(1, int(page or 1))

        clauses: list[str] = []
        params: list[Any] = []

        if st == "pending":
            clauses.append("w.status = 'pending'")
        elif st == "paid":
            clauses.append("w.status IN ('paid', 'approved')")
        elif st == "processing":
            clauses.append("w.status = 'processing'")
        elif st == "rejected":
            clauses.append("w.status = 'rejected'")

        if m == "xrocket":
            clauses.append("COALESCE(w.payment_method, 'bep20') = 'xrocket'")
        elif m in ("binance", "binance_uid"):
            clauses.append("COALESCE(w.payment_method, 'bep20') IN ('binance_uid', 'binance')")
        elif m == "bep20":
            clauses.append("COALESCE(w.payment_method, 'bep20') = 'bep20'")

        if tr == "organic":
            clauses.append("COALESCE(u.trust_status, 'organic') IN ('organic', 'whitelisted')")
        elif tr in ("duplicate", "flagged"):
            clauses.append("COALESCE(u.trust_status, 'organic') NOT IN ('organic', 'whitelisted')")

        if int(days or 0) == 1:
            params.append(tz)
            p_tz = f"${len(params)}"
            clauses.append(
                f"DATE(COALESCE(w.paid_at, w.processed_at, w.created_at) AT TIME ZONE {p_tz}) = (NOW() AT TIME ZONE {p_tz})::DATE"
            )
        elif int(days or 0) > 1:
            params.append(int(days))
            p_days = f"${len(params)}"
            clauses.append(
                f"COALESCE(w.paid_at, w.processed_at, w.created_at) >= NOW() - ({p_days}::INT * INTERVAL '1 day')"
            )

        q_raw = (search_query or "").strip()
        if q_raw:
            q_clean = q_raw.lstrip("#@").strip()
            params.append(f"%{q_clean}%")
            p_like = f"${len(params)}"
            if q_clean.isdigit():
                params.append(int(q_clean))
                p_num = f"${len(params)}"
                clauses.append(
                    f"(w.id = {p_num} OR w.user_id = {p_num} "
                    f"OR COALESCE(u.username, '') ILIKE {p_like} "
                    f"OR COALESCE(w.wallet_bep20, '') ILIKE {p_like} "
                    f"OR COALESCE(w.external_payout_id, '') ILIKE {p_like} "
                    f"OR COALESCE(w.tx_hash, '') ILIKE {p_like})"
                )
            else:
                clauses.append(
                    f"(COALESCE(u.username, '') ILIKE {p_like} "
                    f"OR COALESCE(u.full_name, '') ILIKE {p_like} "
                    f"OR COALESCE(w.wallet_bep20, '') ILIKE {p_like} "
                    f"OR COALESCE(w.external_payout_id, '') ILIKE {p_like} "
                    f"OR COALESCE(w.tx_hash, '') ILIKE {p_like})"
                )

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        count_sql = f"""
            SELECT COUNT(*)::INT
            FROM withdrawals w
            JOIN users u ON u.user_id = w.user_id
            {where_sql}
        """
        total = int(await self.pool.fetchval(count_sql, *params) or 0)
        total_pages = max(1, math.ceil(total / per_p)) if total > 0 else 0
        safe_page = min(req_page, total_pages) if total_pages > 0 else 1
        offset = (safe_page - 1) * per_p

        order_sql = (
            "ORDER BY w.created_at ASC, w.id ASC"
            if st == "pending"
            else "ORDER BY COALESCE(w.processed_at, w.paid_at, w.created_at) DESC, w.id DESC"
        )

        params_page = [*params, per_p, offset]
        p_limit = f"${len(params) + 1}"
        p_offset = f"${len(params) + 2}"
        rows = await self.pool.fetch(
            f"""
            SELECT w.*,
                   COALESCE(w.gross_amount, w.amount) AS gross_amount,
                   COALESCE(w.fee_amount, 0) AS fee_amount,
                   COALESCE(w.net_amount, w.amount) AS net_amount,
                   u.username,
                   u.full_name,
                   COALESCE(u.trust_status, 'organic') AS trust_status,
                   GREATEST(COALESCE(u.warning_count, 0), COALESCE(u.warnings_count, 0)) AS warning_count,
                   u.balance,
                   u.total_earned,
                   (
                       SELECT COUNT(*)::INT
                       FROM withdrawals pw
                       WHERE pw.user_id = w.user_id AND pw.status IN ('paid', 'approved')
                   ) AS user_paid_count,
                   (
                       SELECT COALESCE(SUM(COALESCE(pw.net_amount, pw.amount)), 0)
                       FROM withdrawals pw
                       WHERE pw.user_id = w.user_id AND pw.status IN ('paid', 'approved')
                   ) AS user_paid_sum
            FROM withdrawals w
            JOIN users u ON u.user_id = w.user_id
            {where_sql}
            {order_sql}
            LIMIT {p_limit} OFFSET {p_offset}
            """,
            *params_page,
        )
        return {
            "items": [dict(r) for r in rows],
            "total": total,
            "page": safe_page,
            "total_pages": total_pages,
        }

    async def get_payout_financial_summary(self, tz_name: str = "UTC") -> dict[str, Any]:
        """Compute Today, Yesterday, 7d, 30d, All-Time payout totals, method breakdowns, pending liability & rejections."""
        assert self.pool is not None
        tz = self._safe_tz_name(tz_name)
        row = await self.pool.fetchrow(
            """
            WITH base AS (
                SELECT
                    status,
                    COALESCE(payment_method, 'bep20') AS method,
                    COALESCE(processed_mode, 'manual') AS pmode,
                    COALESCE(gross_amount, amount, 0) AS gross_amt,
                    COALESCE(fee_amount, 0) AS fee_amt,
                    COALESCE(net_amount, amount, 0) AS net_amt,
                    COALESCE(paid_at, processed_at, created_at) AS eff_ts,
                    DATE(COALESCE(paid_at, processed_at, created_at) AT TIME ZONE $1) AS eff_day
                FROM withdrawals
            ),
            now_ref AS (
                SELECT (NOW() AT TIME ZONE $1)::DATE AS today_day
            )
            SELECT
                (SELECT today_day::TEXT FROM now_ref) AS today_date,

                -- Pending queue
                COUNT(*) FILTER (WHERE status = 'pending')::INT AS pending_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status = 'pending'), 0) AS pending_gross_total,
                COALESCE(SUM(net_amt) FILTER (WHERE status = 'pending'), 0) AS pending_net_total,

                -- Rejected totals
                COUNT(*) FILTER (WHERE status = 'rejected')::INT AS rejected_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status = 'rejected'), 0) AS rejected_refunded_total,

                -- Today (paid)
                COUNT(*) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref))::INT AS today_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref)), 0) AS today_gross,
                COALESCE(SUM(fee_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref)), 0) AS today_fee,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref)), 0) AS today_net,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref) AND method = 'xrocket' AND pmode = 'auto_xrocket'), 0) AS today_xrocket_auto,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref) AND method = 'xrocket' AND pmode <> 'auto_xrocket'), 0) AS today_xrocket_admin,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref) AND method IN ('binance_uid', 'binance')), 0) AS today_binance,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day FROM now_ref) AND method = 'bep20'), 0) AS today_bep20,

                -- Yesterday (paid)
                COUNT(*) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day - 1 FROM now_ref))::INT AS yesterday_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day - 1 FROM now_ref)), 0) AS yesterday_gross,
                COALESCE(SUM(fee_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day - 1 FROM now_ref)), 0) AS yesterday_fee,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_day = (SELECT today_day - 1 FROM now_ref)), 0) AS yesterday_net,

                -- Last 7 days (paid)
                COUNT(*) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '7 days')::INT AS d7_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '7 days'), 0) AS d7_gross,
                COALESCE(SUM(fee_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '7 days'), 0) AS d7_fee,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '7 days'), 0) AS d7_net,

                -- Last 30 days (paid)
                COUNT(*) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '30 days')::INT AS d30_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '30 days'), 0) AS d30_gross,
                COALESCE(SUM(fee_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '30 days'), 0) AS d30_fee,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND eff_ts >= NOW() - INTERVAL '30 days'), 0) AS d30_net,

                -- All-Time (paid)
                COUNT(*) FILTER (WHERE status IN ('paid', 'approved'))::INT AS all_count,
                COALESCE(SUM(gross_amt) FILTER (WHERE status IN ('paid', 'approved')), 0) AS all_gross,
                COALESCE(SUM(fee_amt) FILTER (WHERE status IN ('paid', 'approved')), 0) AS all_fee,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved')), 0) AS all_net,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND method = 'xrocket' AND pmode = 'auto_xrocket'), 0) AS all_xrocket_auto,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND method = 'xrocket' AND pmode <> 'auto_xrocket'), 0) AS all_xrocket_admin,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND method IN ('binance_uid', 'binance')), 0) AS all_binance,
                COALESCE(SUM(net_amt) FILTER (WHERE status IN ('paid', 'approved') AND method = 'bep20'), 0) AS all_bep20
            FROM base
            """,
            tz,
        )
        r = dict(row) if row else {}
        return {
            "timezone": tz,
            "today_date": r.get("today_date") or "",
            "pending_count": int(r.get("pending_count") or 0),
            "pending_gross_total": float(r.get("pending_gross_total") or 0),
            "pending_net_total": float(r.get("pending_net_total") or 0),
            "rejected_count": int(r.get("rejected_count") or 0),
            "rejected_refunded_total": float(r.get("rejected_refunded_total") or 0),
            "today": {
                "paid_count": int(r.get("today_count") or 0),
                "gross_total": float(r.get("today_gross") or 0),
                "fee_total": float(r.get("today_fee") or 0),
                "net_paid_total": float(r.get("today_net") or 0),
                "xrocket_auto": float(r.get("today_xrocket_auto") or 0),
                "xrocket_admin": float(r.get("today_xrocket_admin") or 0),
                "binance": float(r.get("today_binance") or 0),
                "bep20": float(r.get("today_bep20") or 0),
            },
            "yesterday": {
                "paid_count": int(r.get("yesterday_count") or 0),
                "gross_total": float(r.get("yesterday_gross") or 0),
                "fee_total": float(r.get("yesterday_fee") or 0),
                "net_paid_total": float(r.get("yesterday_net") or 0),
            },
            "last_7d": {
                "paid_count": int(r.get("d7_count") or 0),
                "gross_total": float(r.get("d7_gross") or 0),
                "fee_total": float(r.get("d7_fee") or 0),
                "net_paid_total": float(r.get("d7_net") or 0),
            },
            "last_30d": {
                "paid_count": int(r.get("d30_count") or 0),
                "gross_total": float(r.get("d30_gross") or 0),
                "fee_total": float(r.get("d30_fee") or 0),
                "net_paid_total": float(r.get("d30_net") or 0),
            },
            "all_time": {
                "paid_count": int(r.get("all_count") or 0),
                "gross_total": float(r.get("all_gross") or 0),
                "fee_total": float(r.get("all_fee") or 0),
                "net_paid_total": float(r.get("all_net") or 0),
                "xrocket_auto": float(r.get("all_xrocket_auto") or 0),
                "xrocket_admin": float(r.get("all_xrocket_admin") or 0),
                "binance": float(r.get("all_binance") or 0),
                "bep20": float(r.get("all_bep20") or 0),
            },
        }

    async def get_daily_payout_spend_paginated(
        self,
        tz_name: str = "UTC",
        page: int = 1,
        per_page: int = 7,
    ) -> dict[str, Any]:
        """Group paid withdrawals by local calendar date in tz_name, paginated newest-first."""
        assert self.pool is not None
        tz = self._safe_tz_name(tz_name)
        per_p = max(1, min(int(per_page or 7), 31))
        req_page = max(1, int(page or 1))

        total_days = int(
            await self.pool.fetchval(
                """
                SELECT COUNT(DISTINCT DATE(COALESCE(paid_at, processed_at, created_at) AT TIME ZONE $1))::INT
                FROM withdrawals
                WHERE status IN ('paid', 'approved')
                """,
                tz,
            )
            or 0
        )
        total_pages = max(1, math.ceil(total_days / per_p)) if total_days > 0 else 0
        safe_page = min(req_page, total_pages) if total_pages > 0 else 1
        offset = (safe_page - 1) * per_p

        rows = await self.pool.fetch(
            """
            SELECT
                DATE(COALESCE(paid_at, processed_at, created_at) AT TIME ZONE $1) AS day,
                COUNT(*)::INT AS count,
                COALESCE(SUM(COALESCE(gross_amount, amount, 0)), 0) AS gross_usdt,
                COALESCE(SUM(COALESCE(fee_amount, 0)), 0) AS fee_usdt,
                COALESCE(SUM(COALESCE(net_amount, amount, 0)), 0) AS net_usdt,
                COALESCE(SUM(COALESCE(net_amount, amount, 0)) FILTER (WHERE COALESCE(payment_method, 'bep20') = 'xrocket'), 0) AS xrocket_net,
                COALESCE(SUM(COALESCE(net_amount, amount, 0)) FILTER (WHERE COALESCE(payment_method, 'bep20') <> 'xrocket'), 0) AS manual_net
            FROM withdrawals
            WHERE status IN ('paid', 'approved')
            GROUP BY 1
            ORDER BY 1 DESC
            LIMIT $2 OFFSET $3
            """,
            tz,
            per_p,
            offset,
        )
        return {
            "timezone": tz,
            "items": [
                {
                    "day": str(r["day"]),
                    "count": int(r["count"]),
                    "gross_usdt": float(r["gross_usdt"] or 0),
                    "fee_usdt": float(r["fee_usdt"] or 0),
                    "net_usdt": float(r["net_usdt"] or 0),
                    "xrocket_net": float(r["xrocket_net"] or 0),
                    "manual_net": float(r["manual_net"] or 0),
                }
                for r in rows
            ],
            "total_days": total_days,
            "page": safe_page,
            "total_pages": total_pages,
        }

    async def get_admin_payout_audit_stats(
        self,
        days: int = 0,
        tz_name: str = "UTC",
    ) -> list[dict[str, Any]]:
        """Group processed (paid/approved/rejected) payouts by admin (plus Auto-System)."""
        assert self.pool is not None
        tz = self._safe_tz_name(tz_name)
        params: list[Any] = []
        time_clause = ""
        if int(days or 0) == 1:
            params.append(tz)
            time_clause = (
                "AND DATE(COALESCE(processed_at, paid_at, created_at) AT TIME ZONE $1) = "
                "(NOW() AT TIME ZONE $1)::DATE"
            )
        elif int(days or 0) > 1:
            params.append(int(days))
            time_clause = (
                "AND COALESCE(processed_at, paid_at, created_at) >= NOW() - ($1::INT * INTERVAL '1 day')"
            )

        rows = await self.pool.fetch(
            f"""
            SELECT
                COALESCE(processed_by, 0) AS admin_id,
                COALESCE(
                    NULLIF(TRIM(processed_by_name), ''),
                    CASE
                        WHEN COALESCE(processed_by, 0) = 0 THEN 'Auto-System'
                        ELSE 'Admin #' || processed_by::TEXT
                    END
                ) AS admin_name,
                COUNT(*) FILTER (WHERE status IN ('paid', 'approved'))::INT AS approved_count,
                COALESCE(SUM(COALESCE(net_amount, amount, 0)) FILTER (WHERE status IN ('paid', 'approved')), 0) AS approved_net_usdt,
                COALESCE(SUM(COALESCE(gross_amount, amount, 0)) FILTER (WHERE status IN ('paid', 'approved')), 0) AS approved_gross_usdt,
                COUNT(*) FILTER (WHERE status = 'rejected')::INT AS rejected_count,
                COALESCE(SUM(COALESCE(gross_amount, amount, 0)) FILTER (WHERE status = 'rejected'), 0) AS rejected_usdt,
                MAX(COALESCE(processed_at, paid_at, created_at)) AS last_action_at
            FROM withdrawals
            WHERE status IN ('paid', 'approved', 'rejected')
            {time_clause}
            GROUP BY 1, 2
            ORDER BY approved_count DESC, rejected_count DESC, last_action_at DESC
            """,
            *params,
        )
        return [
            {
                "admin_id": int(r["admin_id"]),
                "admin_name": str(r["admin_name"]),
                "approved_count": int(r["approved_count"] or 0),
                "approved_net_usdt": float(r["approved_net_usdt"] or 0),
                "approved_gross_usdt": float(r["approved_gross_usdt"] or 0),
                "rejected_count": int(r["rejected_count"] or 0),
                "rejected_usdt": float(r["rejected_usdt"] or 0),
                "last_action_at": r["last_action_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Admin Panel Queries (Phase 3)
    # ------------------------------------------------------------------
    async def get_admin_stats(self) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                (SELECT COUNT(*)::INT FROM users) AS total_users,
                (SELECT COUNT(*)::INT FROM users WHERE ip_verified = TRUE) AS verified_users,
                (SELECT COUNT(*)::INT FROM users
                 WHERE ip_is_duplicate = TRUE AND referrer_id IS NOT NULL) AS duplicate_ip_referrals_blocked,
                (SELECT COUNT(*)::INT FROM user_tasks
                 WHERE status = 'monitoring' AND expires_at > NOW()) AS active_monitored_tasks,
                (SELECT COUNT(*)::INT FROM withdrawals WHERE status = 'pending') AS pending_wd_count,
                (SELECT COALESCE(SUM(amount), 0) FROM withdrawals WHERE status = 'pending') AS pending_wd_usdt,
                (SELECT COALESCE(SUM(amount), 0) FROM withdrawals WHERE status IN ('approved', 'paid')) AS total_paid_usdt,
                (SELECT COUNT(*)::INT FROM user_tasks WHERE status = 'penalized') AS penalized_leaves
            """
        )
        return dict(row) if row else {}

    async def get_all_force_channels(self) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch("SELECT * FROM force_channels ORDER BY id ASC")
        return [dict(r) for r in rows]

    async def add_force_channel(
        self, chat_id: str, title: str, invite_link: str
    ) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            INSERT INTO force_channels (chat_id, title, invite_link, is_active)
            VALUES ($1, $2, $3, TRUE)
            ON CONFLICT (chat_id) DO UPDATE
                SET title = EXCLUDED.title,
                    invite_link = EXCLUDED.invite_link,
                    is_active = TRUE
            RETURNING *
            """,
            chat_id,
            title,
            invite_link,
        )
        await self.invalidate_force_channels_cache()
        return dict(row)

    async def toggle_force_channel(self, channel_id: int) -> Optional[bool]:
        assert self.pool is not None
        new_state = await self.pool.fetchval(
            "UPDATE force_channels SET is_active = NOT is_active WHERE id = $1 RETURNING is_active",
            channel_id,
        )
        await self.invalidate_force_channels_cache()
        return new_state

    async def delete_force_channel(self, channel_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute("DELETE FROM force_channels WHERE id = $1", channel_id)
        await self.invalidate_force_channels_cache()
        return res.endswith("1")

    async def get_all_tasks(self) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch("SELECT * FROM tasks ORDER BY id DESC")
        return [dict(r) for r in rows]

    async def add_task(
        self,
        chat_id: str,
        title: str,
        invite_link: str,
        reward: Decimal,
        stay_hours: int,
        max_users: int,
        platform: str = "telegram",
        task_type: str = "tg_join",
        target_x_handle: Optional[str] = None,
        target_tweet_id: Optional[str] = None,
        min_followers: int = 0,
        min_account_age_days: int = 0,
        target_tt_handle: Optional[str] = None,
        target_tt_sec_uid: Optional[str] = None,
        target_tt_video_id: Optional[str] = None,
        min_likes: int = 0,
        min_videos: int = 0,
        allow_duplicates: Optional[bool] = None,
        client_order_id: Optional[int] = None,
    ) -> dict[str, Any]:
        assert self.pool is not None
        if allow_duplicates is None:
            default_allow = await self.get_setting("antifraud_default_allow_duplicates", "false")
            allow_duplicates = default_allow.lower() == "true"

        row = await self.pool.fetchrow(
            """
            INSERT INTO tasks (
                chat_id, title, invite_link, reward, stay_hours, max_users, is_active,
                platform, task_type, target_x_handle, target_tweet_id,
                min_followers, min_account_age_days,
                target_tt_handle, target_tt_sec_uid, target_tt_video_id,
                min_likes, min_videos, allow_duplicates, client_order_id
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, TRUE,
                $7, $8, $9, $10, $11, $12,
                $13, $14, $15, $16, $17, $18, $19
            )
            RETURNING *
            """,
            chat_id,
            title,
            invite_link,
            reward,
            stay_hours,
            max_users,
            platform,
            task_type,
            target_x_handle,
            target_tweet_id,
            int(min_followers),
            int(min_account_age_days),
            target_tt_handle,
            target_tt_sec_uid,
            target_tt_video_id,
            int(min_likes),
            int(min_videos),
            bool(allow_duplicates),
            int(client_order_id) if client_order_id is not None else None,
        )
        return dict(row)

    async def toggle_task(self, task_id: int) -> Optional[bool]:
        assert self.pool is not None
        return await self.pool.fetchval(
            "UPDATE tasks SET is_active = NOT is_active WHERE id = $1 RETURNING is_active",
            task_id,
        )

    async def toggle_task_allow_duplicates(self, task_id: int) -> Optional[bool]:
        assert self.pool is not None
        return await self.pool.fetchval(
            "UPDATE tasks SET allow_duplicates = NOT COALESCE(allow_duplicates, FALSE) WHERE id = $1 RETURNING allow_duplicates",
            int(task_id),
        )

    async def delete_task(self, task_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute("DELETE FROM tasks WHERE id = $1", task_id)
        return res.endswith("1")

    async def find_user(self, query: str) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        cleaned = query.strip()
        if cleaned.isdigit():
            row = await self.pool.fetchrow(
                "SELECT * FROM users WHERE user_id = $1", int(cleaned)
            )
        else:
            uname = cleaned.lstrip("@")
            row = await self.pool.fetchrow(
                "SELECT * FROM users WHERE LOWER(username) = LOWER($1) LIMIT 1",
                uname,
            )
        return dict(row) if row else None

    async def adjust_user_balance(self, user_id: int, delta: Decimal) -> Optional[Decimal]:
        assert self.pool is not None
        val = await self.pool.fetchval(
            "UPDATE users SET balance = balance + $2 WHERE user_id = $1 RETURNING balance",
            user_id,
            delta,
        )
        return Decimal(val) if val is not None else None

    async def reset_user_warnings(self, user_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            "UPDATE users SET warnings_count = 0 WHERE user_id = $1",
            user_id,
        )
        return res.endswith("1")

    async def toggle_user_ban(self, user_id: int) -> Optional[bool]:
        assert self.pool is not None
        return await self.pool.fetchval(
            "UPDATE users SET is_banned = NOT is_banned WHERE user_id = $1 RETURNING is_banned",
            user_id,
        )

    async def get_all_active_user_ids(self) -> list[int]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            "SELECT user_id FROM users WHERE is_banned = FALSE ORDER BY user_id ASC"
        )
        return [int(r["user_id"]) for r in rows]

    # ------------------------------------------------------------------
    # IP Verification & Redis Set Management (Phase 4)
    # ------------------------------------------------------------------
    async def warm_ip_seen_cache(self) -> int:
        """Load all distinct non-null ip_address values from PostgreSQL into Redis set ip:seen."""
        if not self.redis:
            return 0
        assert self.pool is not None
        try:
            rows = await self.pool.fetch(
                "SELECT DISTINCT ip_address FROM users WHERE ip_address IS NOT NULL AND ip_address <> ''"
            )
            ips = [r["ip_address"] for r in rows]
            if ips:
                for i in range(0, len(ips), 500):
                    await self.redis.sadd(IP_SEEN_KEY, *ips[i : i + 500])
            logger.info("Warmed Redis '%s' set with %d distinct IP(s).", IP_SEEN_KEY, len(ips))
            return len(ips)
        except Exception as exc:
            logger.warning("Failed to warm Redis ip:seen cache: %s", exc)
            return 0

    async def check_ip_rate_limit(self, user_id: int, ttl: int = 10) -> bool:
        """Allow at most 1 /api/verify-ip request per user every `ttl` seconds."""
        if not self.redis:
            return True
        try:
            key = f"{IP_RL_PREFIX}{user_id}"
            acquired = await self.redis.set(key, "1", nx=True, ex=ttl)
            return bool(acquired)
        except Exception:
            return True

    async def is_ip_duplicate_for_user(self, user_id: int, ip_address: str) -> bool:
        """
        O(1) Redis SISMEMBER fast path + PostgreSQL source-of-truth confirmation
        so retries by the same user never cause false positives.
        """
        if not ip_address or ip_address == "unknown":
            return False

        if self.redis:
            try:
                seen = await self.redis.sismember(IP_SEEN_KEY, ip_address)
                if not seen:
                    return False
            except Exception:
                pass

        assert self.pool is not None
        other = await self.pool.fetchval(
            "SELECT 1 FROM users WHERE ip_address = $1 AND user_id <> $2 LIMIT 1",
            ip_address,
            user_id,
        )
        return bool(other)

    async def mark_ip_verified(
        self, user_id: int, ip_address: str, is_duplicate: bool
    ) -> None:
        assert self.pool is not None
        reason = "duplicate_ip" if is_duplicate else None
        await self.pool.execute(
            """
            UPDATE users
            SET ip_address = $2,
                ip_verified = TRUE,
                ip_is_duplicate = $3,
                referral_blocked_reason = $4
            WHERE user_id = $1
            """,
            user_id,
            ip_address,
            is_duplicate,
            reason,
        )
        if not is_duplicate and self.redis and ip_address and ip_address != "unknown":
            try:
                await self.redis.sadd(IP_SEEN_KEY, ip_address)
            except Exception:
                pass

    async def reset_user_ip_verification(self, user_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            """
            UPDATE users
            SET ip_verified = FALSE,
                ip_is_duplicate = FALSE,
                ip_address = NULL,
                referral_blocked_reason = NULL
            WHERE user_id = $1
            """,
            user_id,
        )
        return res.endswith("1")

    async def count_other_users_with_ip(self, user_id: int, ip_address: str) -> int:
        if not ip_address:
            return 0
        assert self.pool is not None
        count = await self.pool.fetchval(
            "SELECT COUNT(*)::INT FROM users WHERE ip_address = $1 AND user_id <> $2",
            ip_address,
            user_id,
        )
        return int(count or 0)

    # ------------------------------------------------------------------
    # Task Channel Message & Deep-Link Pending Target (Phase 5)
    # ------------------------------------------------------------------
    async def set_task_channel_message_id(self, task_id: int, message_id: int) -> None:
        assert self.pool is not None
        await self.pool.execute(
            "UPDATE tasks SET channel_message_id = $2 WHERE id = $1",
            task_id,
            message_id,
        )

    async def set_pending_task_target(
        self, user_id: int, task_id: int, ttl: int = 600
    ) -> None:
        if self.redis:
            try:
                await self.redis.setex(f"{PENDING_TASK_PREFIX}{user_id}", ttl, str(task_id))
                return
            except Exception:
                pass
        self._pending_tasks_fallback[user_id] = task_id

    async def pop_pending_task_target(self, user_id: int) -> Optional[int]:
        if self.redis:
            try:
                key = f"{PENDING_TASK_PREFIX}{user_id}"
                val = await self.redis.get(key)
                if val is not None:
                    await self.redis.delete(key)
                    return int(val) if str(val).isdigit() else None
            except Exception:
                pass
        return self._pending_tasks_fallback.pop(user_id, None)

    # ------------------------------------------------------------------
    # Mini App Queries, Locks & Preferences (Phase 1)
    # ------------------------------------------------------------------
    async def get_recent_referrals(
        self, user_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT user_id, username, full_name, referral_credited,
                   ip_is_duplicate, created_at
            FROM users
            WHERE referrer_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            user_id,
            limit,
        )
        return [dict(r) for r in rows]

    async def get_recent_approved_payouts(self, limit: int = 10) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT w.id, w.user_id, w.amount, w.tx_hash,
                   COALESCE(w.processed_at, w.created_at) AS created_at,
                   u.full_name, u.username
            FROM withdrawals w
            JOIN users u ON u.user_id = w.user_id
            WHERE w.status IN ('approved', 'paid')
            ORDER BY COALESCE(w.paid_at, w.processed_at, w.created_at) DESC
            LIMIT $1
            """,
            limit,
        )
        return [dict(r) for r in rows]

    async def get_user_task_history(
        self, user_id: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT ut.id AS user_task_id, ut.task_id, ut.reward_paid,
                   ut.status, ut.joined_at, ut.expires_at,
                   t.title, t.invite_link, t.stay_hours,
                   COALESCE(t.platform, 'telegram') AS platform,
                   COALESCE(t.task_type, 'tg_join') AS task_type
            FROM user_tasks ut
            JOIN tasks t ON t.id = ut.task_id
            WHERE ut.user_id = $1
              AND (ut.status <> 'monitoring' OR ut.expires_at <= NOW())
            ORDER BY ut.joined_at DESC
            LIMIT $2
            """,
            user_id,
            limit,
        )
        return [dict(r) for r in rows]

    async def acquire_lock(self, key: str, ttl: int = 5) -> bool:
        """Acquire a short-lived distributed lock (Redis SET NX EX) with in-memory fallback."""
        if self.redis:
            try:
                acquired = await self.redis.set(key, "1", nx=True, ex=ttl)
                return bool(acquired)
            except Exception as exc:
                logger.debug("Redis acquire_lock(%s) failed; falling back: %s", key, exc)
        if key in self._locks_fallback:
            return False
        self._locks_fallback.add(key)
        return True

    async def release_lock(self, key: str) -> None:
        if self.redis:
            try:
                await self.redis.delete(key)
            except Exception:
                pass
        self._locks_fallback.discard(key)

    async def get_user_preferences(self, user_id: int) -> dict[str, bool]:
        key = f"{PREFS_PREFIX}{user_id}"
        if self.redis:
            try:
                raw = await self.redis.hgetall(key)
                if raw:
                    return {
                        k: str(raw.get(k, str(default))).lower() == "true"
                        for k, default in DEFAULT_USER_PREFS.items()
                    }
            except Exception as exc:
                logger.debug("Redis get_user_preferences(%s) failed: %s", user_id, exc)
        stored = self._prefs_fallback.get(user_id)
        return {**DEFAULT_USER_PREFS, **(stored or {})}

    async def set_user_preferences(
        self, user_id: int, updates: dict[str, bool]
    ) -> dict[str, bool]:
        current = await self.get_user_preferences(user_id)
        for k in DEFAULT_USER_PREFS:
            if k in updates and updates[k] is not None:
                current[k] = bool(updates[k])

        key = f"{PREFS_PREFIX}{user_id}"
        if self.redis:
            try:
                await self.redis.hset(
                    key,
                    mapping={k: "true" if v else "false" for k, v in current.items()},
                )
            except Exception as exc:
                logger.debug("Redis set_user_preferences(%s) failed: %s", user_id, exc)
        self._prefs_fallback[user_id] = dict(current)
        return current

    # ------------------------------------------------------------------
    # X (Twitter) Accounts & Verification Helpers (Phase X-1)
    # ------------------------------------------------------------------
    async def get_user_x_account(self, user_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM user_x_accounts WHERE user_id = $1",
            user_id,
        )
        return dict(row) if row else None

    async def get_x_account_owner(self, x_user_id: str) -> Optional[int]:
        """Return the Telegram user_id that currently owns x_user_id, or None."""
        assert self.pool is not None
        owner = await self.pool.fetchval(
            "SELECT user_id FROM user_x_accounts WHERE x_user_id = $1",
            str(x_user_id),
        )
        return int(owner) if owner is not None else None

    async def upsert_user_x_account(
        self,
        user_id: int,
        x_user_id: str,
        x_username: str,
        display_name: Optional[str],
        followers_count: int,
        following_count: int,
        account_created_at: Optional[datetime],
    ) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            INSERT INTO user_x_accounts (
                user_id, x_user_id, x_username, display_name,
                followers_count, following_count, account_created_at,
                verified_at, last_synced_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, NOW(), NOW())
            ON CONFLICT (user_id) DO UPDATE
                SET x_user_id = EXCLUDED.x_user_id,
                    x_username = EXCLUDED.x_username,
                    display_name = EXCLUDED.display_name,
                    followers_count = EXCLUDED.followers_count,
                    following_count = EXCLUDED.following_count,
                    account_created_at = COALESCE(EXCLUDED.account_created_at, user_x_accounts.account_created_at),
                    verified_at = NOW(),
                    last_synced_at = NOW()
            RETURNING *
            """,
            user_id,
            str(x_user_id),
            x_username.lower(),
            display_name,
            int(followers_count),
            int(following_count),
            account_created_at,
        )
        return dict(row)

    async def update_user_x_sync(
        self,
        user_id: int,
        x_username: str,
        display_name: Optional[str],
        followers_count: int,
        following_count: int,
        account_created_at: Optional[datetime] = None,
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE user_x_accounts
            SET x_username = $2,
                display_name = $3,
                followers_count = $4,
                following_count = $5,
                account_created_at = COALESCE($6, account_created_at),
                last_synced_at = NOW()
            WHERE user_id = $1
            RETURNING *
            """,
            user_id,
            x_username.lower(),
            display_name,
            int(followers_count),
            int(following_count),
            account_created_at,
        )
        return dict(row) if row else None

    async def set_x_verify_pending(
        self, user_id: int, username: str, code: str, ttl: int = 900
    ) -> None:
        payload = {"username": username.lower(), "code": code}
        if self.redis:
            try:
                await self.redis.setex(
                    f"{X_VERIFY_PREFIX}{user_id}",
                    ttl,
                    json.dumps(payload),
                )
                return
            except Exception as exc:
                logger.debug("Redis set_x_verify_pending(%s) failed: %s", user_id, exc)
        self._x_verify_fallback[user_id] = (payload, time.time() + ttl)

    async def get_x_verify_pending(self, user_id: int) -> Optional[dict[str, str]]:
        if self.redis:
            try:
                raw = await self.redis.get(f"{X_VERIFY_PREFIX}{user_id}")
                if raw:
                    data = json.loads(raw)
                    if isinstance(data, dict) and data.get("username") and data.get("code"):
                        return {
                            "username": str(data["username"]),
                            "code": str(data["code"]),
                        }
                return None
            except Exception as exc:
                logger.debug("Redis get_x_verify_pending(%s) failed: %s", user_id, exc)
        entry = self._x_verify_fallback.get(user_id)
        if not entry:
            return None
        payload, exp = entry
        if time.time() > exp:
            self._x_verify_fallback.pop(user_id, None)
            return None
        return payload

    async def delete_x_verify_pending(self, user_id: int) -> None:
        if self.redis:
            try:
                await self.redis.delete(f"{X_VERIFY_PREFIX}{user_id}")
            except Exception:
                pass
        self._x_verify_fallback.pop(user_id, None)

    async def check_x_connect_rate_limit(
        self, user_id: int, max_requests: int = 5, window_seconds: int = 600
    ) -> bool:
        """Allow at most `max_requests` X connect start calls per `window_seconds` per user."""
        if self.redis:
            try:
                key = f"{X_RL_PREFIX}{user_id}"
                count = await self.redis.incr(key)
                if count == 1:
                    await self.redis.expire(key, window_seconds)
                return int(count) <= max_requests
            except Exception as exc:
                logger.debug("Redis check_x_connect_rate_limit(%s) failed: %s", user_id, exc)

        now = time.time()
        cutoff = now - window_seconds
        timestamps = [ts for ts in self._x_rl_fallback.get(user_id, []) if ts > cutoff]
        if len(timestamps) >= max_requests:
            self._x_rl_fallback[user_id] = timestamps
            return False
        timestamps.append(now)
        self._x_rl_fallback[user_id] = timestamps
        return True

    async def get_stale_x_accounts(
        self, interval_days: int = 7, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return up to `limit` X accounts whose last_synced_at is older than `interval_days`."""
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT user_id, x_user_id, x_username, last_synced_at
            FROM user_x_accounts
            WHERE last_synced_at <= NOW() - ($1 * INTERVAL '1 day')
            ORDER BY last_synced_at ASC
            LIMIT $2
            """,
            max(1, int(interval_days)),
            limit,
        )
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # TikTok Accounts & Verification Helpers (Phase TT-1)
    # ------------------------------------------------------------------
    async def get_user_tiktok_account(self, user_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM user_tiktok_accounts WHERE user_id = $1",
            user_id,
        )
        return dict(row) if row else None

    async def get_tiktok_account_owner(self, tt_user_id: str) -> Optional[int]:
        """Return the Telegram user_id that currently owns tt_user_id, or None."""
        assert self.pool is not None
        owner = await self.pool.fetchval(
            "SELECT user_id FROM user_tiktok_accounts WHERE tt_user_id = $1",
            str(tt_user_id),
        )
        return int(owner) if owner is not None else None

    async def upsert_user_tiktok_account(
        self,
        user_id: int,
        tt_user_id: str,
        tt_sec_uid: Optional[str],
        tt_username: str,
        display_name: Optional[str],
        followers_count: int,
        following_count: int,
        likes_count: int,
        video_count: int,
        is_private: bool = False,
    ) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            INSERT INTO user_tiktok_accounts (
                user_id, tt_user_id, tt_sec_uid, tt_username, display_name,
                followers_count, following_count, likes_count, video_count,
                is_private, verified_at, last_synced_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NOW(), NOW())
            ON CONFLICT (user_id) DO UPDATE
                SET tt_user_id = EXCLUDED.tt_user_id,
                    tt_sec_uid = COALESCE(NULLIF(EXCLUDED.tt_sec_uid, ''), user_tiktok_accounts.tt_sec_uid),
                    tt_username = EXCLUDED.tt_username,
                    display_name = EXCLUDED.display_name,
                    followers_count = EXCLUDED.followers_count,
                    following_count = EXCLUDED.following_count,
                    likes_count = EXCLUDED.likes_count,
                    video_count = EXCLUDED.video_count,
                    is_private = EXCLUDED.is_private,
                    verified_at = NOW(),
                    last_synced_at = NOW()
            RETURNING *
            """,
            user_id,
            str(tt_user_id),
            (tt_sec_uid or "").strip() or None,
            tt_username.lower(),
            display_name,
            int(followers_count),
            int(following_count),
            int(likes_count),
            int(video_count),
            bool(is_private),
        )
        return dict(row)

    async def update_user_tiktok_sync(
        self,
        user_id: int,
        tt_username: str,
        tt_sec_uid: Optional[str],
        display_name: Optional[str],
        followers_count: int,
        following_count: int,
        likes_count: int,
        video_count: int,
        is_private: bool = False,
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE user_tiktok_accounts
            SET tt_username = $2,
                tt_sec_uid = COALESCE(NULLIF($3, ''), tt_sec_uid),
                display_name = $4,
                followers_count = $5,
                following_count = $6,
                likes_count = $7,
                video_count = $8,
                is_private = $9,
                last_synced_at = NOW()
            WHERE user_id = $1
            RETURNING *
            """,
            user_id,
            tt_username.lower(),
            (tt_sec_uid or "").strip() or None,
            display_name,
            int(followers_count),
            int(following_count),
            int(likes_count),
            int(video_count),
            bool(is_private),
        )
        return dict(row) if row else None

    async def set_tt_verify_pending(
        self, user_id: int, username: str, code: str, ttl: int = 900
    ) -> None:
        payload = {"username": username.lower(), "code": code}
        if self.redis:
            try:
                await self.redis.setex(
                    f"{TT_VERIFY_PREFIX}{user_id}",
                    ttl,
                    json.dumps(payload),
                )
                return
            except Exception as exc:
                logger.debug("Redis set_tt_verify_pending(%s) failed: %s", user_id, exc)
        self._tt_verify_fallback[user_id] = (payload, time.time() + ttl)

    async def get_tt_verify_pending(self, user_id: int) -> Optional[dict[str, str]]:
        if self.redis:
            try:
                raw = await self.redis.get(f"{TT_VERIFY_PREFIX}{user_id}")
                if raw:
                    data = json.loads(raw)
                    if isinstance(data, dict) and data.get("username") and data.get("code"):
                        return {
                            "username": str(data["username"]),
                            "code": str(data["code"]),
                        }
                return None
            except Exception as exc:
                logger.debug("Redis get_tt_verify_pending(%s) failed: %s", user_id, exc)
        entry = self._tt_verify_fallback.get(user_id)
        if not entry:
            return None
        payload, exp = entry
        if time.time() > exp:
            self._tt_verify_fallback.pop(user_id, None)
            return None
        return payload

    async def delete_tt_verify_pending(self, user_id: int) -> None:
        if self.redis:
            try:
                await self.redis.delete(f"{TT_VERIFY_PREFIX}{user_id}")
            except Exception:
                pass
        self._tt_verify_fallback.pop(user_id, None)

    async def check_tt_connect_rate_limit(
        self, user_id: int, max_requests: int = 5, window_seconds: int = 600
    ) -> bool:
        """Allow at most `max_requests` TikTok connect start calls per `window_seconds` per user."""
        if self.redis:
            try:
                key = f"{TT_RL_PREFIX}{user_id}"
                count = await self.redis.incr(key)
                if count == 1:
                    await self.redis.expire(key, window_seconds)
                return int(count) <= max_requests
            except Exception as exc:
                logger.debug("Redis check_tt_connect_rate_limit(%s) failed: %s", user_id, exc)

        now = time.time()
        cutoff = now - window_seconds
        timestamps = [ts for ts in self._tt_rl_fallback.get(user_id, []) if ts > cutoff]
        if len(timestamps) >= max_requests:
            self._tt_rl_fallback[user_id] = timestamps
            return False
        timestamps.append(now)
        self._tt_rl_fallback[user_id] = timestamps
        return True

    async def get_stale_tiktok_accounts(
        self, interval_days: int = 7, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return up to `limit` TikTok accounts whose last_synced_at is older than `interval_days`."""
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT user_id, tt_user_id, tt_sec_uid, tt_username, last_synced_at
            FROM user_tiktok_accounts
            WHERE last_synced_at <= NOW() - ($1 * INTERVAL '1 day')
            ORDER BY last_synced_at ASC
            LIMIT $2
            """,
            max(1, int(interval_days)),
            limit,
        )
        return [dict(r) for r in rows]

    async def check_and_set_cooldown(self, key: str, ttl: int = 15) -> int:
        """
        Enforce a per-key cooldown (`SET key 1 NX EX ttl`).
        Returns 0 if acquired cleanly, or remaining cooldown seconds (>0) if active.
        """
        if self.redis:
            try:
                acquired = await self.redis.set(key, "1", nx=True, ex=ttl)
                if acquired:
                    return 0
                rem = await self.redis.ttl(key)
                return max(1, int(rem)) if rem and rem > 0 else ttl
            except Exception as exc:
                logger.debug("Redis check_and_set_cooldown(%s) failed: %s", key, exc)

        # In-memory fallback
        now = time.time()
        if not hasattr(self, "_cooldowns_fallback"):
            self._cooldowns_fallback: dict[str, float] = {}
        exp = self._cooldowns_fallback.get(key, 0.0)
        if exp > now:
            return max(1, int(exp - now))
        self._cooldowns_fallback[key] = now + ttl
        return 0

    # ------------------------------------------------------------------
    # AdsGram Monetization Helpers (Phase A-1)
    # ------------------------------------------------------------------
    async def log_ad_event(
        self,
        user_id: int,
        ad_type: str,
        block_id: Optional[str] = None,
        reward_usdt: Decimal | float | str = Decimal("0"),
        status: str = "credited",
        external_ref: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert a single ad_events audit/payout row and return it as a dict."""
        assert self.pool is not None
        reward_dec = Decimal(str(reward_usdt))
        row = await self.pool.fetchrow(
            """
            INSERT INTO ad_events (
                user_id, ad_type, block_id, reward_usdt, status, external_ref
            )
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING *
            """,
            int(user_id),
            str(ad_type).strip().lower(),
            (block_id or "").strip() or None,
            reward_dec,
            str(status).strip().lower(),
            external_ref,
        )
        return dict(row)

    async def get_user_daily_ad_count(self, user_id: int, ad_type: str) -> int:
        """Count 'credited' ad_events for a user and ad_type since UTC midnight."""
        assert self.pool is not None
        count = await self.pool.fetchval(
            """
            SELECT COUNT(*)
            FROM ad_events
            WHERE user_id = $1
              AND ad_type = $2
              AND status = 'credited'
              AND created_at >= (DATE_TRUNC('day', NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
            """,
            int(user_id),
            str(ad_type).strip().lower(),
        )
        return int(count or 0)

    async def get_ads_stats_summary(self) -> dict[str, Any]:
        """
        Return today's (UTC) and all-time ad views + USDT paid out broken down by ad_type
        for the Admin Dashboard.
        """
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT
                ad_type,
                COUNT(*) FILTER (
                    WHERE status IN ('credited', 'logged')
                      AND created_at >= (DATE_TRUNC('day', NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
                ) AS today_views,
                COALESCE(SUM(reward_usdt) FILTER (
                    WHERE status = 'credited'
                      AND created_at >= (DATE_TRUNC('day', NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
                ), 0) AS today_payout,
                COUNT(*) FILTER (
                    WHERE status IN ('credited', 'logged')
                ) AS all_time_views,
                COALESCE(SUM(reward_usdt) FILTER (
                    WHERE status = 'credited'
                ), 0) AS all_time_payout
            FROM ad_events
            GROUP BY ad_type
            """
        )

        def _empty_bucket() -> dict[str, Any]:
            return {
                "total_views": 0,
                "total_payout_usdt": 0.0,
                "by_type": {
                    "rewarded": {"views": 0, "payout_usdt": 0.0},
                    "task": {"views": 0, "payout_usdt": 0.0},
                    "interstitial": {"views": 0, "payout_usdt": 0.0},
                },
            }

        today = _empty_bucket()
        all_time = _empty_bucket()

        for r in rows:
            t = str(r["ad_type"] or "").strip().lower()
            t_views = int(r["today_views"] or 0)
            t_payout = float(Decimal(r["today_payout"] or 0))
            a_views = int(r["all_time_views"] or 0)
            a_payout = float(Decimal(r["all_time_payout"] or 0))

            if t not in today["by_type"]:
                today["by_type"][t] = {"views": 0, "payout_usdt": 0.0}
                all_time["by_type"][t] = {"views": 0, "payout_usdt": 0.0}

            today["by_type"][t]["views"] = t_views
            today["by_type"][t]["payout_usdt"] = t_payout
            today["total_views"] += t_views
            today["total_payout_usdt"] = round(today["total_payout_usdt"] + t_payout, 4)

            all_time["by_type"][t]["views"] = a_views
            all_time["by_type"][t]["payout_usdt"] = a_payout
            all_time["total_views"] += a_views
            all_time["total_payout_usdt"] = round(all_time["total_payout_usdt"] + a_payout, 4)

        return {"today": today, "all_time": all_time}

    # ------------------------------------------------------------------
    # Phase N-1: Notifications, Filtered Task Alerts & Daily Streak Helpers
    # ------------------------------------------------------------------
    async def touch_user_active(self, user_id: int) -> None:
        """Best-effort update of users.last_active_at for audience filtering."""
        assert self.pool is not None
        try:
            await self.pool.execute(
                "UPDATE users SET last_active_at = NOW() WHERE user_id = $1",
                int(user_id),
            )
        except Exception:
            pass

    async def update_user_notification_prefs(
        self,
        user_id: int,
        notify_commission: Optional[bool] = None,
        notify_tasks: Optional[bool] = None,
        notify_streak: Optional[bool] = None,
    ) -> dict[str, bool]:
        """Update per-user Telegram DM notification toggles and return updated prefs."""
        assert self.pool is not None
        sets: list[str] = []
        args: list[Any] = []
        idx = 1
        if notify_commission is not None:
            sets.append(f"notify_commission = ${idx}")
            args.append(bool(notify_commission))
            idx += 1
        if notify_tasks is not None:
            sets.append(f"notify_tasks = ${idx}")
            args.append(bool(notify_tasks))
            idx += 1
        if notify_streak is not None:
            sets.append(f"notify_streak = ${idx}")
            args.append(bool(notify_streak))
            idx += 1

        if sets:
            args.append(int(user_id))
            row = await self.pool.fetchrow(
                f"""
                UPDATE users
                SET {', '.join(sets)}
                WHERE user_id = ${idx}
                RETURNING notify_commission, notify_tasks, notify_streak
                """,
                *args,
            )
        else:
            row = await self.pool.fetchrow(
                """
                SELECT notify_commission, notify_tasks, notify_streak
                FROM users
                WHERE user_id = $1
                """,
                int(user_id),
            )
        if not row:
            return {"commission": True, "tasks": True, "streak": True}
        return {
            "commission": bool(row["notify_commission"]),
            "tasks": bool(row["notify_tasks"]),
            "streak": bool(row["notify_streak"]),
        }

    async def get_user_today_activity_counts(
        self,
        user_id: int,
        tz_name: str = "Asia/Dhaka",
    ) -> dict[str, int]:
        """Count valid tasks and credited ads completed since local midnight in tz_name."""
        assert self.pool is not None
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo

        try:
            tz = ZoneInfo((tz_name or "Asia/Dhaka").strip())
        except Exception:
            tz = _tz.utc

        now_local = datetime.now(tz)
        midnight_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        midnight_utc = midnight_local.astimezone(_tz.utc)

        row = await self.pool.fetchrow(
            """
            SELECT
                (
                    SELECT COUNT(*)::INT
                    FROM user_tasks
                    WHERE user_id = $1
                      AND status IN ('monitoring', 'completed_safe')
                      AND joined_at >= $2
                ) AS tasks_today,
                (
                    SELECT COUNT(*)::INT
                    FROM ad_events
                    WHERE user_id = $1
                      AND status = 'credited'
                      AND created_at >= $2
                ) AS ads_today
            """,
            int(user_id),
            midnight_utc,
        )
        if not row:
            return {"tasks_today": 0, "ads_today": 0}
        return {
            "tasks_today": int(row["tasks_today"] or 0),
            "ads_today": int(row["ads_today"] or 0),
        }

    async def get_task_alert_recipients(
        self,
        task_id: int,
        audience_filter: str = "all",
    ) -> list[int]:
        """
        Query eligible non-banned users with notify_tasks = TRUE who have NOT yet
        completed/submitted `task_id`, filtered by `audience_filter`.
        Automatically excludes `'duplicate'` users when task has `allow_duplicates = FALSE`.
        """
        assert self.pool is not None
        filt = (audience_filter or "all").strip().lower()

        af_enabled = (await self.get_setting("antifraud_enabled", "true")).lower() == "true"
        task_row = await self.pool.fetchrow(
            "SELECT COALESCE(allow_duplicates, FALSE) AS allow_duplicates FROM tasks WHERE id = $1",
            int(task_id),
        )
        exclude_duplicates = af_enabled and (not bool(task_row["allow_duplicates"]) if task_row else True)

        extra_clause = ""
        if exclude_duplicates:
            extra_clause += "\n              AND COALESCE(u.trust_status, 'organic') <> 'duplicate'\n"

        if filt == "active_7d":
            extra_clause += """
              AND (
                  COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '7 days'
                  OR u.last_checkin_date >= CURRENT_DATE - 7
                  OR EXISTS (
                      SELECT 1 FROM user_tasks ut7
                      WHERE ut7.user_id = u.user_id AND ut7.joined_at >= NOW() - INTERVAL '7 days'
                  )
              )
            """
        elif filt == "active_30d":
            extra_clause += """
              AND (
                  COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '30 days'
                  OR u.last_checkin_date >= CURRENT_DATE - 30
                  OR EXISTS (
                      SELECT 1 FROM user_tasks ut30
                      WHERE ut30.user_id = u.user_id AND ut30.joined_at >= NOW() - INTERVAL '30 days'
                  )
              )
            """
        elif filt == "x_verified":
            extra_clause += """
              AND EXISTS (
                  SELECT 1 FROM user_x_accounts ux WHERE ux.user_id = u.user_id
              )
            """
        elif filt == "tiktok_verified":
            extra_clause += """
              AND EXISTS (
                  SELECT 1 FROM user_tiktok_accounts utt WHERE utt.user_id = u.user_id
              )
            """

        rows = await self.pool.fetch(
            f"""
            SELECT u.user_id
            FROM users u
            WHERE u.is_banned = FALSE
              AND COALESCE(u.notify_tasks, TRUE) = TRUE
              AND NOT EXISTS (
                  SELECT 1 FROM user_tasks ut
                  WHERE ut.user_id = u.user_id AND ut.task_id = $1
              )
              {extra_clause}
            ORDER BY u.user_id ASC
            """,
            int(task_id),
        )
        return [int(r["user_id"]) for r in rows]

    async def get_task_alert_audience_counts(self, task_id: int) -> dict[str, int]:
        """Return live eligible recipient counts for each task alert audience filter."""
        assert self.pool is not None
        af_enabled = (await self.get_setting("antifraud_enabled", "true")).lower() == "true"
        task_row = await self.pool.fetchrow(
            "SELECT COALESCE(allow_duplicates, FALSE) AS allow_duplicates FROM tasks WHERE id = $1",
            int(task_id),
        )
        exclude_duplicates = af_enabled and (not bool(task_row["allow_duplicates"]) if task_row else True)

        row = await self.pool.fetchrow(
            """
            WITH eligible AS (
                SELECT
                    u.user_id,
                    COALESCE(u.last_active_at, u.created_at) AS active_ts,
                    u.last_checkin_date
                FROM users u
                WHERE u.is_banned = FALSE
                  AND COALESCE(u.notify_tasks, TRUE) = TRUE
                  AND (NOT $2::BOOLEAN OR COALESCE(u.trust_status, 'organic') <> 'duplicate')
                  AND NOT EXISTS (
                      SELECT 1 FROM user_tasks ut
                      WHERE ut.user_id = u.user_id AND ut.task_id = $1
                  )
            )
            SELECT
                COUNT(*)::INT AS all_count,
                COUNT(*) FILTER (
                    WHERE active_ts >= NOW() - INTERVAL '7 days'
                       OR last_checkin_date >= CURRENT_DATE - 7
                       OR EXISTS (
                           SELECT 1 FROM user_tasks ut7
                           WHERE ut7.user_id = eligible.user_id
                             AND ut7.joined_at >= NOW() - INTERVAL '7 days'
                       )
                )::INT AS active_7d_count,
                COUNT(*) FILTER (
                    WHERE active_ts >= NOW() - INTERVAL '30 days'
                       OR last_checkin_date >= CURRENT_DATE - 30
                       OR EXISTS (
                           SELECT 1 FROM user_tasks ut30
                           WHERE ut30.user_id = eligible.user_id
                             AND ut30.joined_at >= NOW() - INTERVAL '30 days'
                       )
                )::INT AS active_30d_count,
                COUNT(*) FILTER (
                    WHERE EXISTS (
                        SELECT 1 FROM user_x_accounts ux WHERE ux.user_id = eligible.user_id
                    )
                )::INT AS x_verified_count,
                COUNT(*) FILTER (
                    WHERE EXISTS (
                        SELECT 1 FROM user_tiktok_accounts utt WHERE utt.user_id = eligible.user_id
                    )
                )::INT AS tiktok_verified_count
            FROM eligible
            """,
            int(task_id),
            exclude_duplicates,
        )
        if not row:
            return {
                "all": 0,
                "active_7d": 0,
                "active_30d": 0,
                "x_verified": 0,
                "tiktok_verified": 0,
            }
        return {
            "all": int(row["all_count"] or 0),
            "active_7d": int(row["active_7d_count"] or 0),
            "active_30d": int(row["active_30d_count"] or 0),
            "x_verified": int(row["x_verified_count"] or 0),
            "tiktok_verified": int(row["tiktok_verified_count"] or 0),
        }

    async def get_streak_reminder_candidates(
        self,
        today_date: Any,
        include_zero_streak: bool = True,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """
        Return non-banned users with notify_streak = TRUE who haven't checked in today
        and haven't received today's streak reminder yet.
        Includes users with streak_days > 0, and (when include_zero_streak=True) users
        active within the last 14 days.
        """
        assert self.pool is not None
        if include_zero_streak:
            streak_clause = """
              AND (
                  COALESCE(u.streak_days, 0) > 0
                  OR COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '14 days'
                  OR EXISTS (
                      SELECT 1 FROM user_tasks ut14
                      WHERE ut14.user_id = u.user_id AND ut14.joined_at >= NOW() - INTERVAL '14 days'
                  )
              )
            """
        else:
            streak_clause = "AND COALESCE(u.streak_days, 0) > 0"

        rows = await self.pool.fetch(
            f"""
            SELECT
                u.user_id,
                COALESCE(u.streak_days, 0)::INT AS streak_days,
                u.last_checkin_date
            FROM users u
            WHERE u.is_banned = FALSE
              AND COALESCE(u.notify_streak, TRUE) = TRUE
              AND u.last_checkin_date IS DISTINCT FROM $1
              AND u.last_streak_reminder_date IS DISTINCT FROM $1
              {streak_clause}
            ORDER BY COALESCE(u.streak_days, 0) DESC, u.user_id ASC
            LIMIT $2
            """,
            today_date,
            int(limit),
        )
        return [dict(r) for r in rows]

    async def mark_streak_reminder_sent(self, user_ids: list[int], today_date: Any) -> None:
        """Record that today's streak reminder was dispatched to the given user IDs."""
        if not user_ids:
            return
        assert self.pool is not None
        await self.pool.execute(
            """
            UPDATE users
            SET last_streak_reminder_date = $2
            WHERE user_id = ANY($1::BIGINT[])
            """,
            [int(uid) for uid in user_ids],
            today_date,
        )

    async def get_streak_admin_stats(self, today_date: Any) -> dict[str, Any]:
        """Return live admin dashboard statistics for Daily Streak & TM Token."""
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                (
                    SELECT COUNT(*)::INT
                    FROM users
                    WHERE last_checkin_date = $1
                ) AS checkins_today,
                (
                    SELECT COALESCE(SUM(amount), 0)
                    FROM tm_transactions
                    WHERE tx_type = 'daily_streak'
                      AND created_at >= NOW() - INTERVAL '24 hours'
                ) AS tm_paid_24h,
                (
                    SELECT COALESCE(SUM(tm_total_earned), 0)
                    FROM users
                ) AS tm_all_time,
                (
                    SELECT COALESCE(MAX(streak_days), 0)::INT
                    FROM users
                    WHERE last_checkin_date >= ($1::DATE - 1)
                ) AS longest_active_streak,
                (
                    SELECT COALESCE(MAX(best_streak), 0)::INT
                    FROM users
                ) AS all_time_best_streak
            """,
            today_date,
        )
        if not row:
            return {
                "checkins_today": 0,
                "tm_paid_today": 0.0,
                "tm_all_time": 0.0,
                "longest_active_streak": 0,
                "all_time_best_streak": 0,
            }
        return {
            "checkins_today": int(row["checkins_today"] or 0),
            "tm_paid_today": float(Decimal(row["tm_paid_24h"] or 0)),
            "tm_all_time": float(Decimal(row["tm_all_time"] or 0)),
            "longest_active_streak": int(row["longest_active_streak"] or 0),
            "all_time_best_streak": int(row["all_time_best_streak"] or 0),
        }

    # ------------------------------------------------------------------
    # Phase AF-1: Multi-Layer Anti-Fraud, Persistent Device Lock & Payout Locks
    # ------------------------------------------------------------------
    async def get_earliest_registered_device_id(
        self, device_ids: list[str]
    ) -> Optional[str]:
        assert self.pool is not None
        cleaned = [d.strip() for d in device_ids if d and d.strip()]
        if not cleaned:
            return None
        row = await self.pool.fetchrow(
            """
            SELECT device_id
            FROM user_devices
            WHERE device_id = ANY($1::TEXT[])
            ORDER BY first_seen_at ASC
            LIMIT 1
            """,
            cleaned,
        )
        return str(row["device_id"]) if row else None

    async def upsert_user_device(
        self,
        user_id: int,
        device_id: str,
        hardware_hash: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO user_devices (
                    user_id, device_id, hardware_hash, ip_address, user_agent, first_seen_at, last_seen_at
                )
                VALUES ($1, $2, $3, $4, $5, NOW(), NOW())
                ON CONFLICT (user_id, device_id) DO UPDATE SET
                    hardware_hash = COALESCE(EXCLUDED.hardware_hash, user_devices.hardware_hash),
                    ip_address    = COALESCE(EXCLUDED.ip_address, user_devices.ip_address),
                    user_agent    = COALESCE(EXCLUDED.user_agent, user_devices.user_agent),
                    last_seen_at  = NOW()
                """,
                int(user_id),
                device_id,
                hardware_hash,
                ip_address,
                user_agent,
            )
            await conn.execute(
                """
                UPDATE users
                SET primary_device_id = COALESCE(primary_device_id, $2),
                    hardware_hash = COALESCE($3, hardware_hash)
                WHERE user_id = $1
                """,
                int(user_id),
                device_id,
                hardware_hash,
            )

    async def get_users_for_device(self, device_id: str) -> list[int]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT user_id
            FROM user_devices
            WHERE device_id = $1
            ORDER BY first_seen_at ASC, id ASC
            """,
            device_id,
        )
        return [int(r["user_id"]) for r in rows]

    async def get_recent_ip_device_peers(
        self,
        ip_address: str,
        exclude_user_id: int,
        hours: int = 24,
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT DISTINCT ON (ud.user_id)
                   ud.user_id,
                   ud.hardware_hash,
                   ud.first_seen_at,
                   u.referrer_id
            FROM user_devices ud
            JOIN users u ON u.user_id = ud.user_id
            WHERE ud.ip_address = $1
              AND ud.user_id <> $2
              AND ud.last_seen_at >= NOW() - ($3 * INTERVAL '1 hour')
            ORDER BY ud.user_id, ud.first_seen_at ASC
            """,
            ip_address,
            int(exclude_user_id),
            int(hours),
        )
        result = [dict(r) for r in rows]
        result.sort(key=lambda r: r.get("first_seen_at") or datetime.min)
        return result

    async def user_has_hardware_hash(self, user_id: int, hardware_hash: str) -> bool:
        assert self.pool is not None
        val = await self.pool.fetchval(
            """
            SELECT EXISTS(
                SELECT 1 FROM users WHERE user_id = $1 AND LOWER(hardware_hash) = LOWER($2)
                UNION ALL
                SELECT 1 FROM user_devices WHERE user_id = $1 AND LOWER(hardware_hash) = LOWER($2)
            )
            """,
            int(user_id),
            hardware_hash,
        )
        return bool(val)

    async def update_user_antifraud_state(
        self,
        user_id: int,
        trust_status: Optional[str] = None,
        duplicate_reason: Optional[str] = None,
        primary_user_id: Optional[int] = None,
        min_risk_score: int = 0,
        is_vpn_flagged: bool = False,
    ) -> None:
        assert self.pool is not None
        await self.pool.execute(
            """
            UPDATE users
            SET trust_status = CASE
                    WHEN COALESCE(trust_status, 'organic') = 'whitelisted' THEN 'whitelisted'
                    WHEN $2::TEXT IS NOT NULL THEN $2::TEXT
                    ELSE COALESCE(trust_status, 'organic')
                END,
                duplicate_reason = CASE
                    WHEN COALESCE(trust_status, 'organic') = 'whitelisted' THEN duplicate_reason
                    ELSE COALESCE(duplicate_reason, $3::TEXT)
                END,
                primary_user_id = CASE
                    WHEN COALESCE(trust_status, 'organic') = 'whitelisted' THEN primary_user_id
                    ELSE COALESCE(primary_user_id, $4::BIGINT)
                END,
                risk_score = LEAST(100, GREATEST(COALESCE(risk_score, 0), $5::INT)),
                is_vpn_flagged = COALESCE(is_vpn_flagged, FALSE) OR $6::BOOLEAN
            WHERE user_id = $1
            """,
            int(user_id),
            trust_status,
            duplicate_reason,
            int(primary_user_id) if primary_user_id is not None else None,
            int(min_risk_score),
            bool(is_vpn_flagged),
        )

    async def claim_or_get_payout_identity_lock(
        self,
        identity_type: str,
        identity_value: str,
        user_id: int,
    ) -> Optional[int]:
        """
        Atomically insert a permanent lock row if unused, and return the authoritative owner_user_id.
        """
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO payout_identity_locks (identity_type, identity_value, owner_user_id)
                VALUES ($1, $2, $3)
                ON CONFLICT (identity_type, identity_value) DO NOTHING
                """,
                identity_type,
                identity_value,
                int(user_id),
            )
            owner_id = await conn.fetchval(
                """
                SELECT owner_user_id
                FROM payout_identity_locks
                WHERE identity_type = $1 AND identity_value = $2
                """,
                identity_type,
                identity_value,
            )
            return int(owner_id) if owner_id is not None else None

    async def flag_shared_payout_conflict(
        self, user_id: int, conflict_owner_id: int
    ) -> None:
        assert self.pool is not None
        await self.pool.execute(
            """
            UPDATE users
            SET risk_score = LEAST(100, COALESCE(risk_score, 0) + 40),
                trust_status = CASE
                    WHEN COALESCE(trust_status, 'organic') = 'whitelisted' THEN 'whitelisted'
                    ELSE 'duplicate'
                END,
                duplicate_reason = CASE
                    WHEN COALESCE(trust_status, 'organic') = 'whitelisted' THEN duplicate_reason
                    ELSE COALESCE(duplicate_reason, 'shared_payout')
                END,
                primary_user_id = CASE
                    WHEN COALESCE(trust_status, 'organic') = 'whitelisted' THEN primary_user_id
                    ELSE COALESCE(primary_user_id, $2)
                END
            WHERE user_id = $1
            """,
            int(user_id),
            int(conflict_owner_id),
        )

    async def users_share_device(self, user_a: int, user_b: int) -> bool:
        assert self.pool is not None
        val = await self.pool.fetchval(
            """
            SELECT EXISTS(
                SELECT 1
                FROM user_devices a
                JOIN user_devices b ON a.device_id = b.device_id
                WHERE a.user_id = $1 AND b.user_id = $2
            )
            """,
            int(user_a),
            int(user_b),
        )
        return bool(val)

    async def users_share_hardware_and_ip(self, user_a: int, user_b: int) -> bool:
        assert self.pool is not None
        val = await self.pool.fetchval(
            """
            SELECT EXISTS(
                SELECT 1
                FROM user_devices a
                JOIN user_devices b
                  ON a.hardware_hash IS NOT NULL
                 AND LOWER(a.hardware_hash) = LOWER(b.hardware_hash)
                 AND (
                     (a.ip_address IS NOT NULL AND a.ip_address = b.ip_address)
                     OR (a.last_seen_at >= NOW() - INTERVAL '7 days' AND b.last_seen_at >= NOW() - INTERVAL '7 days')
                 )
                WHERE a.user_id = $1 AND b.user_id = $2
            )
            """,
            int(user_a),
            int(user_b),
        )
        return bool(val)

    async def get_task_device_claim_owner(
        self, task_id: int, device_id: str
    ) -> Optional[int]:
        assert self.pool is not None
        owner = await self.pool.fetchval(
            """
            SELECT user_id
            FROM task_device_claims
            WHERE task_id = $1 AND device_id = $2
            """,
            int(task_id),
            device_id,
        )
        return int(owner) if owner is not None else None

    async def record_task_device_claim(
        self,
        task_id: int,
        device_id: Optional[str],
        user_id: int,
        ip_address: Optional[str] = None,
    ) -> None:
        if not device_id:
            return
        assert self.pool is not None
        await self.pool.execute(
            """
            INSERT INTO task_device_claims (task_id, device_id, user_id, ip_address)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (task_id, device_id) DO NOTHING
            """,
            int(task_id),
            device_id,
            int(user_id),
            ip_address,
        )

    async def get_antifraud_admin_stats(self) -> dict[str, int]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                (SELECT COUNT(*)::INT FROM users WHERE COALESCE(trust_status, 'organic') = 'organic') AS organic_users,
                (SELECT COUNT(*)::INT FROM users WHERE COALESCE(trust_status, 'organic') = 'duplicate') AS duplicate_users,
                (SELECT COUNT(*)::INT FROM users WHERE COALESCE(trust_status, 'organic') = 'whitelisted') AS whitelisted_users,
                (SELECT COUNT(*)::INT FROM payout_identity_locks) AS locked_payout_identities
            """
        )
        if not row:
            return {
                "organic_users": 0,
                "duplicate_users": 0,
                "whitelisted_users": 0,
                "locked_payout_identities": 0,
            }
        return {
            "organic_users": int(row["organic_users"] or 0),
            "duplicate_users": int(row["duplicate_users"] or 0),
            "whitelisted_users": int(row["whitelisted_users"] or 0),
            "locked_payout_identities": int(row["locked_payout_identities"] or 0),
        }

    async def get_flagged_duplicate_users(
        self, limit: int = 8, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        assert self.pool is not None
        total = await self.pool.fetchval(
            "SELECT COUNT(*)::INT FROM users WHERE COALESCE(trust_status, 'organic') = 'duplicate'"
        )
        rows = await self.pool.fetch(
            """
            SELECT u.user_id,
                   u.username,
                   u.full_name,
                   u.duplicate_reason,
                   COALESCE(u.risk_score, 0) AS risk_score,
                   u.primary_user_id,
                   u.primary_device_id,
                   COALESCE(u.is_vpn_flagged, FALSE) AS is_vpn_flagged,
                   u.is_banned,
                   u.created_at,
                   (
                       SELECT COUNT(DISTINCT ud2.user_id)::INT
                       FROM user_devices ud2
                       WHERE ud2.device_id = u.primary_device_id
                   ) AS device_cluster_count
            FROM users u
            WHERE COALESCE(u.trust_status, 'organic') = 'duplicate'
            ORDER BY COALESCE(u.risk_score, 0) DESC, u.created_at DESC
            LIMIT $1 OFFSET $2
            """,
            int(limit),
            int(offset),
        )
        return [dict(r) for r in rows], int(total or 0)

    async def get_flagged_user_detail(self, user_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT u.*,
                   (
                       SELECT COUNT(DISTINCT ud2.user_id)::INT
                       FROM user_devices ud2
                       WHERE ud2.device_id = u.primary_device_id
                   ) AS device_cluster_count
            FROM users u
            WHERE u.user_id = $1
            """,
            int(user_id),
        )
        return dict(row) if row else None

    async def set_user_trust_status(
        self, user_id: int, trust_status: str
    ) -> bool:
        assert self.pool is not None
        status_norm = trust_status.strip().lower()
        if status_norm not in ("organic", "duplicate", "whitelisted"):
            return False
        if status_norm == "whitelisted":
            res = await self.pool.execute(
                """
                UPDATE users
                SET trust_status = 'whitelisted',
                    ip_is_duplicate = FALSE
                WHERE user_id = $1
                """,
                int(user_id),
            )
        else:
            res = await self.pool.execute(
                """
                UPDATE users
                SET trust_status = $2
                WHERE user_id = $1
                """,
                int(user_id),
                status_norm,
            )
        return res.endswith("1")

    async def set_user_banned(self, user_id: int, banned: bool = True) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            "UPDATE users SET is_banned = $2 WHERE user_id = $1",
            int(user_id),
            bool(banned),
        )
        return res.endswith("1")

    # ------------------------------------------------------------------
    # Phase O-1: Client Order Marketplace (@TaskMineOrderBot)
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_order_row(row: Any) -> dict[str, Any]:
        data = dict(row)
        raw_extra = data.get("extra_options")
        if isinstance(raw_extra, str):
            try:
                data["extra_options"] = json.loads(raw_extra)
            except Exception:
                data["extra_options"] = {}
        elif raw_extra is None:
            data["extra_options"] = {}
        return data

    async def upsert_order_client(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
    ) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            INSERT INTO order_clients (user_id, username, first_name)
            VALUES ($1, $2, $3)
            ON CONFLICT (user_id) DO UPDATE
            SET username = COALESCE(EXCLUDED.username, order_clients.username),
                first_name = COALESCE(EXCLUDED.first_name, order_clients.first_name),
                updated_at = NOW()
            RETURNING *
            """,
            int(user_id),
            (username or "").strip().lstrip("@") or None,
            (first_name or "").strip() or None,
        )
        return dict(row)

    async def get_order_client(self, user_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM order_clients WHERE user_id = $1",
            int(user_id),
        )
        return dict(row) if row else None

    async def list_order_packages(self, active_only: bool = False) -> list[dict[str, Any]]:
        assert self.pool is not None
        if active_only:
            rows = await self.pool.fetch(
                "SELECT * FROM order_packages WHERE is_active = TRUE ORDER BY sort_order ASC, id ASC"
            )
        else:
            rows = await self.pool.fetch(
                "SELECT * FROM order_packages ORDER BY sort_order ASC, id ASC"
            )
        return [dict(r) for r in rows]

    async def get_order_package(self, package_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM order_packages WHERE id = $1",
            int(package_id),
        )
        return dict(row) if row else None

    async def toggle_order_package(self, package_id: int) -> Optional[bool]:
        assert self.pool is not None
        return await self.pool.fetchval(
            "UPDATE order_packages SET is_active = NOT is_active WHERE id = $1 RETURNING is_active",
            int(package_id),
        )

    async def update_order_package(
        self,
        package_id: int,
        price_per_1k: Optional[Decimal] = None,
        default_worker_reward: Optional[Decimal] = None,
        min_qty: Optional[int] = None,
        max_qty: Optional[int] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        sets: list[str] = []
        args: list[Any] = []
        idx = 1
        if price_per_1k is not None:
            sets.append(f"price_per_1k = ${idx}")
            args.append(Decimal(price_per_1k))
            idx += 1
        if default_worker_reward is not None:
            sets.append(f"default_worker_reward = ${idx}")
            args.append(Decimal(default_worker_reward))
            idx += 1
        if min_qty is not None:
            sets.append(f"min_qty = ${idx}")
            args.append(int(min_qty))
            idx += 1
        if max_qty is not None:
            sets.append(f"max_qty = ${idx}")
            args.append(int(max_qty))
            idx += 1
        if is_active is not None:
            sets.append(f"is_active = ${idx}")
            args.append(bool(is_active))
            idx += 1
        if not sets:
            return await self.get_order_package(package_id)
        args.append(int(package_id))
        row = await self.pool.fetchrow(
            f"UPDATE order_packages SET {', '.join(sets)} WHERE id = ${idx} RETURNING *",
            *args,
        )
        return dict(row) if row else None

    async def create_client_order(
        self,
        client_user_id: int,
        package_id: int,
        platform: str,
        action_type: str,
        task_title: str,
        target_url: str,
        quantity: int,
        quality_tier: str,
        retention_hours: int,
        extra_options: dict[str, Any],
        base_price_usdt: Decimal,
        addon_price_usdt: Decimal,
        final_price_usdt: Decimal,
        default_worker_reward: Decimal,
        target_chat_id: Optional[str] = None,
        target_username: Optional[str] = None,
        instructions: Optional[str] = None,
    ) -> dict[str, Any]:
        assert self.pool is not None
        admin_allow_duplicates = quality_tier != "organic"
        admin_send_push = bool((extra_options or {}).get("priority_push", False))
        admin_retention_hours = int(retention_hours) if platform == "telegram" else 0
        temp_code = f"ORD-TMP-{int(time.time() * 1000)}-{int(client_user_id)}"

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    INSERT INTO client_orders (
                        order_code, client_user_id, package_id, platform, action_type,
                        task_title, target_url, target_chat_id, target_username, instructions,
                        quantity, quality_tier, retention_hours, extra_options,
                        base_price_usdt, addon_price_usdt, final_price_usdt,
                        status, admin_worker_reward, admin_allow_duplicates,
                        admin_retention_hours, admin_send_push
                    )
                    VALUES (
                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9, $10,
                        $11, $12, $13, $14::jsonb,
                        $15, $16, $17,
                        'awaiting_payment', $18, $19,
                        $20, $21
                    )
                    RETURNING *
                    """,
                    temp_code,
                    int(client_user_id),
                    int(package_id),
                    platform,
                    action_type,
                    task_title,
                    target_url,
                    target_chat_id,
                    target_username,
                    instructions,
                    int(quantity),
                    quality_tier,
                    int(retention_hours),
                    json.dumps(extra_options or {}),
                    Decimal(base_price_usdt),
                    Decimal(addon_price_usdt),
                    Decimal(final_price_usdt),
                    Decimal(default_worker_reward),
                    bool(admin_allow_duplicates),
                    int(admin_retention_hours),
                    bool(admin_send_push),
                )
                order_id = int(row["id"])
                order_code = f"ORD-{1000 + order_id}"
                updated = await conn.fetchrow(
                    """
                    UPDATE client_orders
                    SET order_code = $2, updated_at = NOW()
                    WHERE id = $1
                    RETURNING *
                    """,
                    order_id,
                    order_code,
                )
                return self._normalize_order_row(updated)

    async def get_client_order(self, order_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT co.*,
                   oc.username AS client_username,
                   oc.first_name AS client_first_name,
                   op.title AS package_title,
                   op.slug AS package_slug,
                   op.default_worker_reward AS package_default_reward,
                   COALESCE(t.current_users, 0) AS completed_count,
                   COALESCE(t.max_users, co.quantity) AS max_slots,
                   t.is_active AS task_is_active
            FROM client_orders co
            LEFT JOIN order_clients oc ON oc.user_id = co.client_user_id
            LEFT JOIN order_packages op ON op.id = co.package_id
            LEFT JOIN tasks t ON t.id = co.published_task_id
            WHERE co.id = $1
            """,
            int(order_id),
        )
        return self._normalize_order_row(row) if row else None

    async def submit_client_order_payment(
        self,
        order_id: int,
        client_user_id: int,
        payment_method: str,
        payment_reference: str,
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE client_orders
            SET payment_method = $3,
                payment_reference = $4,
                paid_at = NOW(),
                status = 'pending_review',
                updated_at = NOW()
            WHERE id = $1
              AND client_user_id = $2
              AND status = 'awaiting_payment'
            RETURNING *
            """,
            int(order_id),
            int(client_user_id),
            payment_method,
            payment_reference,
        )
        if not row:
            return None
        return await self.get_client_order(int(order_id))

    async def update_client_order_admin_settings(
        self,
        order_id: int,
        admin_worker_reward: Optional[Decimal] = None,
        admin_allow_duplicates: Optional[bool] = None,
        admin_retention_hours: Optional[int] = None,
        admin_send_push: Optional[bool] = None,
        admin_note: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        sets: list[str] = ["updated_at = NOW()"]
        args: list[Any] = []
        idx = 1
        if admin_worker_reward is not None:
            sets.append(f"admin_worker_reward = ${idx}")
            args.append(Decimal(admin_worker_reward))
            idx += 1
        if admin_allow_duplicates is not None:
            sets.append(f"admin_allow_duplicates = ${idx}")
            args.append(bool(admin_allow_duplicates))
            idx += 1
        if admin_retention_hours is not None:
            sets.append(f"admin_retention_hours = ${idx}")
            args.append(int(admin_retention_hours))
            idx += 1
        if admin_send_push is not None:
            sets.append(f"admin_send_push = ${idx}")
            args.append(bool(admin_send_push))
            idx += 1
        if admin_note is not None:
            sets.append(f"admin_note = ${idx}")
            args.append(admin_note)
            idx += 1
        args.append(int(order_id))
        res = await self.pool.execute(
            f"UPDATE client_orders SET {', '.join(sets)} WHERE id = ${idx}",
            *args,
        )
        if not res.endswith("1"):
            return None
        return await self.get_client_order(int(order_id))

    async def list_client_orders_by_client(
        self, client_user_id: int, limit: int = 25
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT co.*,
                   op.title AS package_title,
                   COALESCE(t.current_users, 0) AS completed_count,
                   COALESCE(t.max_users, co.quantity) AS max_slots,
                   t.is_active AS task_is_active
            FROM client_orders co
            LEFT JOIN order_packages op ON op.id = co.package_id
            LEFT JOIN tasks t ON t.id = co.published_task_id
            WHERE co.client_user_id = $1
            ORDER BY co.created_at DESC
            LIMIT $2
            """,
            int(client_user_id),
            int(limit),
        )
        return [self._normalize_order_row(r) for r in rows]

    async def count_client_orders_by_client(self, client_user_id: int) -> int:
        assert self.pool is not None
        val = await self.pool.fetchval(
            "SELECT COUNT(*)::INT FROM client_orders WHERE client_user_id = $1",
            int(client_user_id),
        )
        return int(val or 0)

    async def list_client_orders_by_status(
        self, statuses: list[str], limit: int = 20, offset: int = 0
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT co.*,
                   oc.username AS client_username,
                   oc.first_name AS client_first_name,
                   op.title AS package_title,
                   COALESCE(t.current_users, 0) AS completed_count,
                   COALESCE(t.max_users, co.quantity) AS max_slots
            FROM client_orders co
            LEFT JOIN order_clients oc ON oc.user_id = co.client_user_id
            LEFT JOIN order_packages op ON op.id = co.package_id
            LEFT JOIN tasks t ON t.id = co.published_task_id
            WHERE co.status = ANY($1::TEXT[])
            ORDER BY co.created_at DESC
            LIMIT $2 OFFSET $3
            """,
            statuses,
            int(limit),
            int(offset),
        )
        return [self._normalize_order_row(r) for r in rows]

    async def get_order_marketplace_stats(self) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                COUNT(*) FILTER (WHERE status = 'awaiting_payment')::INT AS awaiting_payment,
                COUNT(*) FILTER (WHERE status = 'pending_review')::INT AS pending_review,
                COUNT(*) FILTER (WHERE status = 'live')::INT AS live,
                COUNT(*) FILTER (WHERE status = 'completed')::INT AS completed,
                COUNT(*) FILTER (WHERE status = 'rejected')::INT AS rejected,
                COALESCE(SUM(final_price_usdt) FILTER (WHERE status IN ('live', 'completed')), 0) AS total_revenue_usdt
            FROM client_orders
            """
        )
        if not row:
            return {
                "awaiting_payment": 0,
                "pending_review": 0,
                "live": 0,
                "completed": 0,
                "rejected": 0,
                "total_revenue_usdt": Decimal("0"),
            }
        return {
            "awaiting_payment": int(row["awaiting_payment"] or 0),
            "pending_review": int(row["pending_review"] or 0),
            "live": int(row["live"] or 0),
            "completed": int(row["completed"] or 0),
            "rejected": int(row["rejected"] or 0),
            "total_revenue_usdt": Decimal(row["total_revenue_usdt"] or 0),
        }

    async def mark_client_order_live(
        self, order_id: int, published_task_id: int, admin_id: int
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    UPDATE client_orders
                    SET status = 'live',
                        published_task_id = $2,
                        reviewed_by = $3,
                        reviewed_at = NOW(),
                        updated_at = NOW()
                    WHERE id = $1
                      AND status = 'pending_review'
                      AND published_task_id IS NULL
                    RETURNING *
                    """,
                    int(order_id),
                    int(published_task_id),
                    int(admin_id),
                )
                if not row:
                    return None
                await conn.execute(
                    """
                    UPDATE order_clients
                    SET total_spent = total_spent + $2,
                        total_orders = total_orders + 1,
                        updated_at = NOW()
                    WHERE user_id = $1
                    """,
                    int(row["client_user_id"]),
                    Decimal(row["final_price_usdt"]),
                )
        return await self.get_client_order(int(order_id))

    async def reject_client_order(
        self, order_id: int, admin_id: int, reason: str
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        refunded_to_balance = False
        refund_amount = Decimal("0")
        new_deposit_balance: Optional[Decimal] = None

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                existing = await conn.fetchrow(
                    """
                    SELECT id, order_code, client_user_id, status, payment_method, final_price_usdt
                    FROM client_orders
                    WHERE id = $1
                      AND status IN ('pending_review', 'awaiting_payment')
                    FOR UPDATE
                    """,
                    int(order_id),
                )
                if not existing:
                    return None

                prev_status = str(existing["status"] or "").lower()
                pay_method = str(existing["payment_method"] or "").lower()
                order_code = str(existing["order_code"] or f"ORD-{1000 + int(order_id)}")

                await conn.execute(
                    """
                    UPDATE client_orders
                    SET status = 'rejected',
                        admin_note = $3,
                        reviewed_by = $2,
                        reviewed_at = NOW(),
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    int(order_id),
                    int(admin_id),
                    reason,
                )

                if prev_status == "pending_review" and pay_method == "deposit_balance":
                    refund_amount = Decimal(existing["final_price_usdt"] or 0)
                    if refund_amount > 0:
                        new_bal = await conn.fetchval(
                            """
                            UPDATE order_clients
                            SET deposit_balance = COALESCE(deposit_balance, 0) + $2,
                                updated_at = NOW()
                            WHERE user_id = $1
                            RETURNING deposit_balance
                            """,
                            int(existing["client_user_id"]),
                            refund_amount,
                        )
                        if new_bal is not None:
                            new_deposit_balance = Decimal(new_bal)
                            refunded_to_balance = True
                            await conn.execute(
                                """
                                INSERT INTO order_balance_transactions (
                                    client_user_id, tx_type, amount_usdt, balance_after, reference_id, note
                                )
                                VALUES ($1, 'order_refund', $2, $3, $4, $5)
                                """,
                                int(existing["client_user_id"]),
                                refund_amount,
                                new_deposit_balance,
                                order_code,
                                f"Auto-refund for rejected order {order_code}: {(reason or '')[:160]}",
                            )

        order = await self.get_client_order(int(order_id))
        if not order:
            return None
        order["refunded_to_balance"] = refunded_to_balance
        order["refund_amount_usdt"] = float(refund_amount)
        if new_deposit_balance is not None:
            order["new_deposit_balance"] = float(new_deposit_balance)
        return order

    async def mark_client_order_completed_by_task(
        self, task_id: int
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE client_orders
            SET status = 'completed',
                updated_at = NOW()
            WHERE published_task_id = $1
              AND status = 'live'
            RETURNING id
            """,
            int(task_id),
        )
        if not row:
            return None
        return await self.get_client_order(int(row["id"]))

    # ------------------------------------------------------------------
    # Phase BC-1: Premium Emoji & Multi-Button Broadcast Studio Queries
    # ------------------------------------------------------------------
    @staticmethod
    def _broadcast_audience_where(audience_filter: str) -> str:
        flt = (audience_filter or "all").strip().lower()
        if flt == "active_7d":
            return (
                "u.is_banned = FALSE "
                "AND COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '7 days'"
            )
        if flt == "active_30d":
            return (
                "u.is_banned = FALSE "
                "AND COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '30 days'"
            )
        if flt == "organic_only":
            return (
                "u.is_banned = FALSE "
                "AND COALESCE(u.trust_status, 'organic') IN ('organic', 'whitelisted')"
            )
        if flt == "unclaimed_streak":
            return (
                "u.is_banned = FALSE "
                "AND (u.last_checkin_date IS NULL OR u.last_checkin_date < CURRENT_DATE)"
            )
        if flt == "zero_tasks":
            return "u.is_banned = FALSE AND COALESCE(u.tasks_completed_count, 0) = 0"
        if flt == "social_connected":
            return (
                "u.is_banned = FALSE AND ("
                "EXISTS (SELECT 1 FROM user_x_accounts x WHERE x.user_id = u.user_id) "
                "OR EXISTS (SELECT 1 FROM user_tiktok_accounts tt WHERE tt.user_id = u.user_id)"
                ")"
            )
        return "u.is_banned = FALSE"

    async def count_broadcast_audience(self, audience_filter: str = "all") -> int:
        assert self.pool is not None
        where_sql = self._broadcast_audience_where(audience_filter)
        val = await self.pool.fetchval(f"SELECT COUNT(*)::INT FROM users u WHERE {where_sql}")
        return int(val or 0)

    async def get_broadcast_audience_counts(self) -> dict[str, int]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                (SELECT COUNT(*)::INT FROM users u WHERE u.is_banned = FALSE) AS all_users,
                (SELECT COUNT(*)::INT FROM users u
                 WHERE u.is_banned = FALSE
                   AND COALESCE(u.trust_status, 'organic') IN ('organic', 'whitelisted')) AS organic_only,
                (SELECT COUNT(*)::INT FROM users u
                 WHERE u.is_banned = FALSE
                   AND COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '7 days') AS active_7d,
                (SELECT COUNT(*)::INT FROM users u
                 WHERE u.is_banned = FALSE
                   AND COALESCE(u.last_active_at, u.created_at) >= NOW() - INTERVAL '30 days') AS active_30d,
                (SELECT COUNT(*)::INT FROM users u
                 WHERE u.is_banned = FALSE
                   AND (u.last_checkin_date IS NULL OR u.last_checkin_date < CURRENT_DATE)) AS unclaimed_streak,
                (SELECT COUNT(*)::INT FROM users u
                 WHERE u.is_banned = FALSE
                   AND COALESCE(u.tasks_completed_count, 0) = 0) AS zero_tasks,
                (SELECT COUNT(*)::INT FROM users u
                 WHERE u.is_banned = FALSE AND (
                     EXISTS (SELECT 1 FROM user_x_accounts x WHERE x.user_id = u.user_id)
                     OR EXISTS (SELECT 1 FROM user_tiktok_accounts tt WHERE tt.user_id = u.user_id)
                 )) AS social_connected,
                (SELECT COUNT(*)::INT FROM broadcast_campaigns WHERE is_template = TRUE) AS templates
            """
        )
        if not row:
            return {
                "all": 0,
                "organic_only": 0,
                "active_7d": 0,
                "active_30d": 0,
                "unclaimed_streak": 0,
                "zero_tasks": 0,
                "social_connected": 0,
                "templates": 0,
            }
        return {
            "all": int(row["all_users"] or 0),
            "organic_only": int(row["organic_only"] or 0),
            "active_7d": int(row["active_7d"] or 0),
            "active_30d": int(row["active_30d"] or 0),
            "unclaimed_streak": int(row["unclaimed_streak"] or 0),
            "zero_tasks": int(row["zero_tasks"] or 0),
            "social_connected": int(row["social_connected"] or 0),
            "templates": int(row["templates"] or 0),
        }

    async def fetch_broadcast_batch(
        self,
        audience_filter: str = "all",
        after_user_id: int = 0,
        limit: int = 100,
    ) -> list[int]:
        assert self.pool is not None
        where_sql = self._broadcast_audience_where(audience_filter)
        rows = await self.pool.fetch(
            f"""
            SELECT u.user_id
            FROM users u
            WHERE {where_sql}
              AND u.user_id > $1
            ORDER BY u.user_id ASC
            LIMIT $2
            """,
            int(after_user_id or 0),
            max(1, int(limit)),
        )
        return [int(r["user_id"]) for r in rows]

    @staticmethod
    def _normalize_broadcast_row(row: Any) -> dict[str, Any]:
        d = dict(row)
        for key in ("entities_json", "buttons_json"):
            val = d.get(key)
            if isinstance(val, str):
                try:
                    d[key] = json.loads(val)
                except Exception:
                    d[key] = []
            elif val is None:
                d[key] = []
        return d

    async def create_broadcast_campaign(
        self,
        *,
        title: Optional[str] = None,
        media_type: str = "text",
        media_file_id: Optional[str] = None,
        html_content: str = "",
        raw_text: Optional[str] = None,
        entities_json: Optional[list[dict[str, Any]]] = None,
        buttons_json: Optional[list[list[dict[str, Any]]]] = None,
        audience_filter: str = "all",
        pin_message: bool = False,
        is_template: bool = False,
        status: str = "draft",
        scheduled_at: Optional[datetime] = None,
        total_targets: int = 0,
        created_by: Optional[int] = None,
    ) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            INSERT INTO broadcast_campaigns (
                title, media_type, media_file_id, html_content, raw_text,
                entities_json, buttons_json, audience_filter, pin_message,
                is_template, status, scheduled_at, total_targets, created_by
            )
            VALUES (
                $1, $2, $3, $4, $5,
                $6::jsonb, $7::jsonb, $8, $9,
                $10, $11, $12, $13, $14
            )
            RETURNING *
            """,
            title,
            (media_type or "text").strip().lower(),
            media_file_id,
            html_content or "",
            raw_text,
            json.dumps(entities_json or []),
            json.dumps(buttons_json or []),
            (audience_filter or "all").strip().lower(),
            bool(pin_message),
            bool(is_template),
            (status or "draft").strip().lower(),
            scheduled_at,
            int(total_targets or 0),
            created_by,
        )
        return self._normalize_broadcast_row(row)

    async def get_broadcast_campaign(self, campaign_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM broadcast_campaigns WHERE id = $1",
            int(campaign_id),
        )
        return self._normalize_broadcast_row(row) if row else None

    async def update_broadcast_progress(
        self,
        campaign_id: int,
        *,
        sent_count: int,
        failed_count: int,
        blocked_count: int,
        last_user_id: int,
    ) -> None:
        assert self.pool is not None
        await self.pool.execute(
            """
            UPDATE broadcast_campaigns
            SET sent_count = $2,
                failed_count = $3,
                blocked_count = $4,
                last_user_id = $5
            WHERE id = $1
            """,
            int(campaign_id),
            int(sent_count),
            int(failed_count),
            int(blocked_count),
            int(last_user_id),
        )

    async def set_broadcast_status(
        self,
        campaign_id: int,
        status: str,
        *,
        completed: bool = False,
        total_targets: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE broadcast_campaigns
            SET status = $2,
                total_targets = COALESCE($3, total_targets),
                completed_at = CASE WHEN $4::BOOLEAN THEN NOW() ELSE completed_at END
            WHERE id = $1
            RETURNING *
            """,
            int(campaign_id),
            status.strip().lower(),
            total_targets,
            bool(completed),
        )
        return self._normalize_broadcast_row(row) if row else None

    async def list_broadcast_templates(self, limit: int = 20) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT * FROM broadcast_campaigns
            WHERE is_template = TRUE
            ORDER BY created_at DESC
            LIMIT $1
            """,
            max(1, int(limit)),
        )
        return [self._normalize_broadcast_row(r) for r in rows]

    async def delete_broadcast_template(self, campaign_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            "UPDATE broadcast_campaigns SET is_template = FALSE WHERE id = $1 AND is_template = TRUE",
            int(campaign_id),
        )
        return res.endswith("1")

    async def list_recent_broadcast_campaigns(self, limit: int = 12) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT * FROM broadcast_campaigns
            WHERE is_template = FALSE
            ORDER BY created_at DESC
            LIMIT $1
            """,
            max(1, int(limit)),
        )
        return [self._normalize_broadcast_row(r) for r in rows]

    async def fetch_due_scheduled_broadcasts(self) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT * FROM broadcast_campaigns
            WHERE status = 'scheduled'
              AND scheduled_at IS NOT NULL
              AND scheduled_at <= NOW()
            ORDER BY scheduled_at ASC
            LIMIT 5
            """
        )
        return [self._normalize_broadcast_row(r) for r in rows]

    # ------------------------------------------------------------------
    # Phase F-1: TM Shop Admin Stats & Promo Codes CRUD
    # ------------------------------------------------------------------
    async def get_tm_shop_admin_stats(self, pool_date: Any) -> dict[str, Any]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT
                COALESCE((SELECT usdt_swapped FROM tm_daily_swap_pool WHERE pool_date = $1), 0) AS today_usdt_swapped,
                COALESCE((SELECT tm_burned FROM tm_daily_swap_pool WHERE pool_date = $1), 0) AS today_tm_burned,
                COALESCE((SELECT swap_count FROM tm_daily_swap_pool WHERE pool_date = $1), 0) AS today_swap_count,
                (SELECT COUNT(*)::INT FROM users WHERE boost_expires_at IS NOT NULL AND boost_expires_at > NOW()) AS active_boosters,
                (SELECT COUNT(*)::INT FROM tm_shop_orders WHERE item_type = 'streak_freeze') AS shields_sold,
                (SELECT COUNT(*)::INT FROM tm_shop_orders WHERE item_type = 'mystery_crate') AS crates_opened,
                (SELECT COALESCE(SUM(tm_spent), 0) FROM tm_shop_orders) AS total_tm_spent
            """,
            pool_date,
        )
        return dict(row) if row else {}

    async def create_promo_code(
        self,
        *,
        code: str,
        reward_type: str,
        reward_amount: Decimal,
        max_claims: int = 100,
        organic_only: bool = True,
        requirement_type: str = "none",
        requirement_count: int = 1,
        expires_at: Optional[datetime] = None,
        created_by: Optional[int] = None,
    ) -> dict[str, Any]:
        assert self.pool is not None
        clean_code = (code or "").strip().upper()
        row = await self.pool.fetchrow(
            """
            INSERT INTO promo_codes (
                code, reward_type, reward_amount, max_claims,
                organic_only, requirement_type, requirement_count,
                is_active, expires_at, created_by
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, TRUE, $8, $9)
            RETURNING *
            """,
            clean_code,
            reward_type.strip().lower(),
            Decimal(reward_amount),
            max(1, int(max_claims)),
            bool(organic_only),
            (requirement_type or "none").strip().lower(),
            max(1, int(requirement_count or 1)),
            expires_at,
            created_by,
        )
        return dict(row)

    async def list_promo_codes(self, limit: int = 20) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT * FROM promo_codes
            ORDER BY created_at DESC
            LIMIT $1
            """,
            max(1, int(limit)),
        )
        return [dict(r) for r in rows]

    async def get_promo_code_by_id(self, promo_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            "SELECT * FROM promo_codes WHERE id = $1",
            int(promo_id),
        )
        return dict(row) if row else None

    async def toggle_promo_code_active(self, promo_id: int) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            UPDATE promo_codes
            SET is_active = NOT COALESCE(is_active, TRUE)
            WHERE id = $1
            RETURNING *
            """,
            int(promo_id),
        )
        return dict(row) if row else None

    async def delete_promo_code(self, promo_id: int) -> bool:
        assert self.pool is not None
        res = await self.pool.execute(
            "DELETE FROM promo_codes WHERE id = $1",
            int(promo_id),
        )
        return res.endswith("1")

    # =========================================================================
    # Phase F-2: Client Order xRocket Deposit Invoices & Balance Checkout
    # =========================================================================

    async def get_order_deposit_invoice(
        self, invoice_id: int, client_user_id: Optional[int] = None
    ) -> Optional[dict[str, Any]]:
        assert self.pool is not None
        if client_user_id is not None:
            row = await self.pool.fetchrow(
                """
                SELECT * FROM order_deposit_invoices
                WHERE id = $1 AND client_user_id = $2
                """,
                int(invoice_id),
                int(client_user_id),
            )
        else:
            row = await self.pool.fetchrow(
                "SELECT * FROM order_deposit_invoices WHERE id = $1",
                int(invoice_id),
            )
        return dict(row) if row else None

    async def list_client_deposit_invoices(
        self, client_user_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT * FROM order_deposit_invoices
            WHERE client_user_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            int(client_user_id),
            max(1, int(limit)),
        )
        return [dict(r) for r in rows]

    async def list_client_balance_transactions(
        self, client_user_id: int, limit: int = 30
    ) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT * FROM order_balance_transactions
            WHERE client_user_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            int(client_user_id),
            max(1, int(limit)),
        )
        return [dict(r) for r in rows]

    async def pay_client_order_with_balance_atomic(
        self, order_id: int, client_user_id: int
    ) -> dict[str, Any]:
        """Atomically pay an awaiting_payment client order from order_clients.deposit_balance."""
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                order_row = await conn.fetchrow(
                    """
                    SELECT id, order_code, client_user_id, status, final_price_usdt
                    FROM client_orders
                    WHERE id = $1 AND client_user_id = $2
                    FOR UPDATE
                    """,
                    int(order_id),
                    int(client_user_id),
                )
                if not order_row:
                    return {"ok": False, "error": "order_not_found", "message": "Order not found."}

                status = str(order_row["status"] or "").lower()
                if status != "awaiting_payment":
                    return {
                        "ok": False,
                        "error": "invalid_status",
                        "message": f"Order is already in '{status}' status.",
                    }

                price = Decimal(order_row["final_price_usdt"] or 0).quantize(Decimal("0.0001"))
                if price <= 0:
                    return {"ok": False, "error": "invalid_amount", "message": "Invalid order price."}

                client_row = await conn.fetchrow(
                    """
                    SELECT user_id, COALESCE(deposit_balance, 0) AS deposit_balance
                    FROM order_clients
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    int(client_user_id),
                )
                if not client_row:
                    return {"ok": False, "error": "client_not_found", "message": "Client account not found."}

                current_bal = Decimal(client_row["deposit_balance"] or 0).quantize(Decimal("0.0001"))
                if current_bal < price:
                    shortfall = (price - current_bal).quantize(Decimal("0.01"))
                    return {
                        "ok": False,
                        "error": "insufficient_balance",
                        "message": f"Insufficient deposit balance. Need ${price:.2f}, available ${current_bal:.2f}.",
                        "available_balance": float(current_bal),
                        "required_amount": float(price),
                        "shortfall_usdt": float(max(shortfall, Decimal("0.01"))),
                    }

                new_bal = (current_bal - price).quantize(Decimal("0.0001"))
                order_code = str(order_row["order_code"] or f"ORD-{1000 + int(order_id)}")
                pay_ref = f"BAL-{order_code}"

                await conn.execute(
                    """
                    UPDATE order_clients
                    SET deposit_balance = $2,
                        updated_at = NOW()
                    WHERE user_id = $1
                    """,
                    int(client_user_id),
                    new_bal,
                )
                await conn.execute(
                    """
                    INSERT INTO order_balance_transactions
                        (client_user_id, tx_type, amount_usdt, balance_after, reference_id, note)
                    VALUES ($1, 'order_payment', $2, $3, $4, $5)
                    """,
                    int(client_user_id),
                    -price,
                    new_bal,
                    pay_ref,
                    f"Paid order {order_code} from deposit balance",
                )
                await conn.execute(
                    """
                    UPDATE client_orders
                    SET payment_method = 'deposit_balance',
                        payment_reference = $2,
                        status = 'pending_review',
                        paid_at = NOW(),
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    int(order_id),
                    pay_ref,
                )

        updated_order = await self.get_client_order(int(order_id))
        return {
            "ok": True,
            "order": updated_order,
            "paid_amount_usdt": float(price),
            "new_deposit_balance": float(new_bal),
            "payment_reference": pay_ref,
        }

    async def get_order_deposits_admin_stats(self) -> dict[str, Any]:
        assert self.pool is not None
        inv_row = await self.pool.fetchrow(
            """
            SELECT
                COUNT(*) FILTER (WHERE status = 'paid')::INT AS paid_count,
                COUNT(*) FILTER (WHERE status = 'active')::INT AS active_count,
                COALESCE(SUM(amount_usdt) FILTER (WHERE status = 'paid'), 0) AS total_xrocket_usdt,
                COALESCE(SUM(bonus_usdt) FILTER (WHERE status = 'paid'), 0) AS total_bonus_usdt
            FROM order_deposit_invoices
            """
        )
        bal_row = await self.pool.fetchrow(
            """
            SELECT
                COALESCE(SUM(deposit_balance), 0) AS active_client_balances,
                COUNT(*) FILTER (WHERE deposit_balance > 0)::INT AS funded_clients
            FROM order_clients
            """
        )
        return {
            "paid_count": int((inv_row["paid_count"] if inv_row else 0) or 0),
            "active_count": int((inv_row["active_count"] if inv_row else 0) or 0),
            "total_xrocket_usdt": Decimal((inv_row["total_xrocket_usdt"] if inv_row else 0) or 0),
            "total_bonus_usdt": Decimal((inv_row["total_bonus_usdt"] if inv_row else 0) or 0),
            "active_client_balances": Decimal((bal_row["active_client_balances"] if bal_row else 0) or 0),
            "funded_clients": int((bal_row["funded_clients"] if bal_row else 0) or 0),
        }

    async def list_recent_order_deposits_admin(self, limit: int = 15) -> list[dict[str, Any]]:
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT inv.*,
                   oc.username AS client_username,
                   oc.first_name AS client_first_name
            FROM order_deposit_invoices inv
            LEFT JOIN order_clients oc ON oc.user_id = inv.client_user_id
            ORDER BY inv.created_at DESC
            LIMIT $1
            """,
            max(1, int(limit)),
        )
        return [dict(r) for r in rows]

    async def admin_adjust_order_client_balance(
        self,
        client_user_id: int,
        delta_usdt: Decimal,
        note: str,
        admin_id: int,
    ) -> dict[str, Any]:
        """Atomically credit or debit a client's deposit_balance from Admin Panel."""
        assert self.pool is not None
        delta = Decimal(delta_usdt).quantize(Decimal("0.0001"))
        if delta == 0:
            return {"ok": False, "error": "Amount cannot be 0."}

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    SELECT user_id, username, COALESCE(deposit_balance, 0) AS deposit_balance
                    FROM order_clients
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    int(client_user_id),
                )
                if not row:
                    # Auto-create order_clients row if admin credits a Telegram user who hasn't opened portal yet
                    if delta < 0:
                        return {"ok": False, "error": "Client not found in order_clients."}
                    await conn.execute(
                        """
                        INSERT INTO order_clients (user_id, deposit_balance, total_deposited)
                        VALUES ($1, 0, 0)
                        ON CONFLICT (user_id) DO NOTHING
                        """,
                        int(client_user_id),
                    )
                    row = await conn.fetchrow(
                        """
                        SELECT user_id, username, COALESCE(deposit_balance, 0) AS deposit_balance
                        FROM order_clients
                        WHERE user_id = $1
                        FOR UPDATE
                        """,
                        int(client_user_id),
                    )

                current_bal = Decimal(row["deposit_balance"] or 0).quantize(Decimal("0.0001"))
                new_bal = (current_bal + delta).quantize(Decimal("0.0001"))
                if new_bal < 0:
                    return {
                        "ok": False,
                        "error": f"Insufficient balance to debit. Current balance: ${current_bal:.4f}",
                    }

                tx_type = "admin_credit" if delta > 0 else "admin_debit"
                if delta > 0:
                    await conn.execute(
                        """
                        UPDATE order_clients
                        SET deposit_balance = $2,
                            total_deposited = COALESCE(total_deposited, 0) + $3,
                            updated_at = NOW()
                        WHERE user_id = $1
                        """,
                        int(client_user_id),
                        new_bal,
                        delta,
                    )
                else:
                    await conn.execute(
                        """
                        UPDATE order_clients
                        SET deposit_balance = $2,
                            updated_at = NOW()
                        WHERE user_id = $1
                        """,
                        int(client_user_id),
                        new_bal,
                    )

                await conn.execute(
                    """
                    INSERT INTO order_balance_transactions
                        (client_user_id, tx_type, amount_usdt, balance_after, reference_id, note)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    """,
                    int(client_user_id),
                    tx_type,
                    delta,
                    new_bal,
                    f"ADMIN-{int(admin_id)}",
                    (note or f"Admin adjustment by {admin_id}").strip()[:240],
                )

        return {
            "ok": True,
            "client_user_id": int(client_user_id),
            "username": row["username"] if row else None,
            "delta_usdt": float(delta),
            "new_balance": float(new_bal),
            "tx_type": tx_type,
        }









