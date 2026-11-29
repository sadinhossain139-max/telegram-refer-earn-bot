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

    @property
    def use_webhook(self) -> bool:
        return bool(self.webhook_url)

    @property
    def full_webhook_url(self) -> str:
        path = self.webhook_path if self.webhook_path.startswith("/") else f"/{self.webhook_path}"
        return f"{self.webhook_url}{path}"


config = Config()
