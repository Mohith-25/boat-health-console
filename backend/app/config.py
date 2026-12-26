"""Runtime settings, read once from environment variables.

Every value has a default that works for local development, so the
backend starts with no .env file. Docker Compose overrides them.
"""
import logging
import os
import secrets
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _random_jwt_secret() -> str:
    logging.getLogger("config").warning(
        "JWT_SECRET not set: using a random secret; logins will not survive a backend restart")
    return secrets.token_hex(32)


DEMO_INGEST_TOKEN = "dev-ingest-token"


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: os.getenv(
            "DATABASE_URL", "postgresql+psycopg://boat:boat@localhost:5432/boat"
        )
    )
    # Signs login tokens. If none is configured, a random one is made at startup:
    # safe by default, at the cost of logging everyone out when the backend restarts.
    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET") or _random_jwt_secret())
    jwt_ttl_minutes: int = field(default_factory=lambda: int(os.getenv("JWT_TTL_MINUTES", "720")))
    # Shared secret the simulator sends with each batch of readings.
    ingest_token: str = field(default_factory=lambda: os.getenv("INGEST_TOKEN") or DEMO_INGEST_TOKEN)
    simulator_url: str = field(
        default_factory=lambda: os.getenv("SIMULATOR_URL", "http://localhost:9000")
    )
    # Background loops. Tests switch them off and drive the engine by hand.
    background_tasks: bool = field(default_factory=lambda: _bool("BACKGROUND_TASKS", True))
    evaluate_interval_s: float = field(
        default_factory=lambda: float(os.getenv("EVALUATE_INTERVAL_S", "0.25"))
    )
    retention_hours: float = field(default_factory=lambda: float(os.getenv("RETENTION_HOURS", "24")))
    seed_demo_users: bool = field(default_factory=lambda: _bool("SEED_DEMO_USERS", True))


settings = Settings()
