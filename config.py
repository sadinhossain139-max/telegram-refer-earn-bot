import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()


def _parse_admin_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


@dataclass(frozen=True)
class Config:
    bot_token: str = field(default_factory=lambda: os.getenv("BOT_TOKEN", "").strip())
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "").strip())
    redis_url: str = field(default_factory=lambda: os.getenv("REDIS_URL", "").strip())
    admin_ids: set[int] = field(default_factory=lambda: _parse_admin_ids(os.getenv("ADMIN_IDS", "")))

    # Webhook (Render) vs Polling (local)
    webhook_url: str = field(default_factory=lambda: os.getenv("WEBHOOK_URL", "").strip().rstrip("/"))
    webhook_path: str = field(default_factory=lambda: os.getenv("WEBHOOK_PATH", "/webhook").strip() or "/webhook")
    webhook_secret: str = field(default_factory=lambda: os.getenv("WEBHOOK_SECRET", "").strip())
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0").strip())
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "8000")))

    # X (Twitter) Task Provider (Phase X-1)
    x_provider: str = field(
        default_factory=lambda: os.getenv("X_PROVIDER", "twitterapi_io").strip().lower() or "twitterapi_io"
    )
    x_api_key: str = field(default_factory=lambda: os.getenv("X_API_KEY", "").strip())
    x_api_base_url: str = field(
        default_factory=lambda: (
            os.getenv("X_API_BASE_URL", "https://api.twitterapi.io/twitter").strip().rstrip("/")
            or "https://api.twitterapi.io/twitter"
        )
    )
    x_cookie_auth_token: str = field(default_factory=lambda: os.getenv("X_COOKIE_AUTH_TOKEN", "").strip())
    x_cookie_ct0: str = field(default_factory=lambda: os.getenv("X_COOKIE_CT0", "").strip())

    # TikTok Task Provider (Phase TT-1)
    tiktok_api_key: str = field(default_factory=lambda: os.getenv("TIKTOK_API_KEY", "").strip())
    tiktok_device_json: str = field(default_factory=lambda: os.getenv("TIKTOK_DEVICE_JSON", "").strip())
    tiktok_profile_source: str = field(
        default_factory=lambda: os.getenv("TIKTOK_PROFILE_SOURCE", "socially").strip().lower() or "socially"
    )

    # AdsGram Monetization System (Phase A-1)
    adsgram_webhook_secret: str = field(
        default_factory=lambda: os.getenv("ADSGRAM_WEBHOOK_SECRET", "").strip()
    )

    # Client Order Marketplace Bot (@TaskMineOrderBot — Phase O-1)
    order_bot_token: str = field(
        default_factory=lambda: os.getenv("ORDER_BOT_TOKEN", "").strip()
    )
    order_bot_username: str = field(
        default_factory=lambda: (
            os.getenv("ORDER_BOT_USERNAME", "TaskMineOrderBot").strip().lstrip("@")
            or "TaskMineOrderBot"
        )
    )
    order_miniapp_url: str = field(
        default_factory=lambda: os.getenv("ORDER_MINIAPP_URL", "").strip().rstrip("/")
    )

    @property
    def use_webhook(self) -> bool:
        return bool(self.webhook_url)

    @property
    def full_webhook_url(self) -> str:
        path = self.webhook_path if self.webhook_path.startswith("/") else f"/{self.webhook_path}"
        return f"{self.webhook_url}{path}"

    @property
    def resolved_order_miniapp_url(self) -> str:
        if self.order_miniapp_url:
            return self.order_miniapp_url
        if self.webhook_url:
            return f"{self.webhook_url.rstrip('/')}/order"
        return ""


config = Config()
