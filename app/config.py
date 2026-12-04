"""
Author: Jacob Wills-Brennan

Application settings, read from environment variables or a local .env file.

In production (APP_ENV=production) the app refuses to start with an unsafe configuration: a
missing or short SECRET_KEY, or the default demo passwords. Development keeps working with no
.env file at all so the project is easy to try out.
"""

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DEV_SECRET_KEY = "dev-only-secret-key-change-before-deploying"
DEFAULT_DEMO_PASSWORDS = ("customer-demo-pass", "agent-demo-pass", "lead-demo-pass")
APP_VERSION = "1.0.0"

logger = logging.getLogger(__name__)


class ConfigurationError(RuntimeError):
    """Raised at startup when the configuration is unsafe or invalid."""


@dataclass(frozen=True)
class RateLimit:
    """At most `limit` requests per `window_seconds`."""

    limit: int
    window_seconds: int


_PERIODS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}


def parse_rate_limit(value: str) -> RateLimit:
    """Parse strings like "10/minute" or "5/hour"."""
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(second|minute|hour|day)\s*", value)
    if not match or int(match.group(1)) < 1:
        raise ConfigurationError(f"Invalid rate limit {value!r}; use a form like '10/minute'.")
    return RateLimit(int(match.group(1)), _PERIODS[match.group(2)])


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    token_minutes: int
    confidence_threshold: float
    knowledge_base_path: Path
    app_env: str = "development"
    refresh_token_days: int = 7
    calibration_set_path: Path = DATA_DIR / "calibration_set.json"
    intent_examples_path: Path = DATA_DIR / "intent_examples.json"
    escalation_rules_path: Path = DATA_DIR / "escalation_rules.json"
    crm_data_path: Path = DATA_DIR / "crm_demo.json"
    ai_reply_mode: str = "extractive"
    anthropic_model: str = "claude-opus-5-5"
    llm_timeout_seconds: float = 15.0
    ai_timeout_seconds: float = 25.0
    login_rate_limit: RateLimit = RateLimit(10, 60)
    register_rate_limit: RateLimit = RateLimit(5, 3600)
    chat_rate_limit: RateLimit = RateLimit(30, 60)
    cookie_secure: bool = False
    auto_migrate: bool = True

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


def _bool(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


def load_settings() -> Settings:
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    secret_key = os.getenv("SECRET_KEY", DEV_SECRET_KEY)
    ai_reply_mode = os.getenv("AI_REPLY_MODE", "extractive").strip().lower()

    settings = Settings(
        app_env=app_env,
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{PROJECT_ROOT / 'support.db'}"),
        secret_key=secret_key,
        token_minutes=int(os.getenv("TOKEN_MINUTES", "30")),
        refresh_token_days=int(os.getenv("REFRESH_TOKEN_DAYS", "7")),
        confidence_threshold=float(os.getenv("CONFIDENCE_THRESHOLD", "0.60")),
        knowledge_base_path=Path(
            os.getenv("KNOWLEDGE_BASE_PATH", str(DATA_DIR / "knowledge_base.json"))
        ),
        calibration_set_path=Path(
            os.getenv("CALIBRATION_SET_PATH", str(DATA_DIR / "calibration_set.json"))
        ),
        intent_examples_path=Path(
            os.getenv("INTENT_EXAMPLES_PATH", str(DATA_DIR / "intent_examples.json"))
        ),
        escalation_rules_path=Path(
            os.getenv("ESCALATION_RULES_PATH", str(DATA_DIR / "escalation_rules.json"))
        ),
        crm_data_path=Path(os.getenv("CRM_DATA_PATH", str(DATA_DIR / "crm_demo.json"))),
        ai_reply_mode=ai_reply_mode,
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "15")),
        ai_timeout_seconds=float(os.getenv("AI_TIMEOUT_SECONDS", "25")),
        login_rate_limit=parse_rate_limit(os.getenv("LOGIN_RATE_LIMIT", "10/minute")),
        register_rate_limit=parse_rate_limit(os.getenv("REGISTER_RATE_LIMIT", "5/hour")),
        chat_rate_limit=parse_rate_limit(os.getenv("CHAT_RATE_LIMIT", "30/minute")),
        cookie_secure=_bool(os.getenv("COOKIE_SECURE", "false")),
        auto_migrate=_bool(os.getenv("AUTO_MIGRATE", "true")),
    )
    validate_settings(settings)
    return settings


def validate_settings(settings: Settings) -> None:
    if settings.app_env not in ("development", "test", "production"):
        raise ConfigurationError("APP_ENV must be development, test, or production.")
    if settings.ai_reply_mode not in ("extractive", "claude"):
        raise ConfigurationError("AI_REPLY_MODE must be 'extractive' or 'claude'.")
    if not 0.0 <= settings.confidence_threshold <= 1.0:
        raise ConfigurationError("CONFIDENCE_THRESHOLD must be between 0.0 and 1.0.")

    if settings.is_production:
        if settings.secret_key == DEV_SECRET_KEY or len(settings.secret_key) < 32:
            raise ConfigurationError(
                "SECRET_KEY must be set to a random string of at least 32 characters in production."
            )
        demo_passwords = {
            os.getenv("DEMO_CUSTOMER_PASSWORD"),
            os.getenv("DEMO_AGENT_PASSWORD"),
            os.getenv("DEMO_LEAD_PASSWORD"),
        }
        if demo_passwords & set(DEFAULT_DEMO_PASSWORDS):
            raise ConfigurationError("Default demo passwords cannot be used in production.")
        if not settings.cookie_secure:
            raise ConfigurationError("COOKIE_SECURE must be true in production (HTTPS only).")
    elif settings.secret_key == DEV_SECRET_KEY:
        logger.warning("SECRET_KEY is not set. Using the development key; do not deploy this.")
