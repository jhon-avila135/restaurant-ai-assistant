"""Settings read once from the environment."""

import os
from dataclasses import dataclass
from pathlib import Path

from app.twilio_whatsapp import TwilioConfig, load_twilio_config
from app.whatsapp import WhatsAppConfig, load_whatsapp_config

PROJECT_ROOT = Path(__file__).resolve().parent.parent

VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_path: Path
    model: str
    effort: str
    admin_token: str | None
    use_claude: bool
    whatsapp: WhatsAppConfig | None = None
    twilio: TwilioConfig | None = None


def load_settings() -> Settings:
    effort = os.getenv("CLAUDE_EFFORT", "low")
    if effort not in VALID_EFFORTS:
        raise ValueError(f"CLAUDE_EFFORT must be one of {sorted(VALID_EFFORTS)}, got {effort!r}")

    # Claude is used whenever credentials exist; without them the app runs the
    # scripted demo assistant so anyone can try the UI for free.
    has_credentials = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))
    force_demo = os.getenv("DEMO_MODE", "").lower() in {"1", "true", "yes"}

    return Settings(
        data_dir=Path(os.getenv("DATA_DIR", PROJECT_ROOT / "data")),
        database_path=Path(os.getenv("DATABASE_PATH", PROJECT_ROOT / "orders.db")),
        model=os.getenv("CLAUDE_MODEL", "claude-opus-5-5"),
        effort=effort,
        admin_token=os.getenv("ADMIN_TOKEN") or None,
        use_claude=has_credentials and not force_demo,
        whatsapp=load_whatsapp_config(),
        twilio=load_twilio_config(),
    )
