"""Configuration loader for AirGuard IoT backend (Section 3 of spec.md)."""

from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv

# Load backend/.env if present (never committed)
_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)


@dataclass(frozen=True)
class Settings:
    db_conn: str
    mqtt_host: str
    mqtt_port: int
    mqtt_username: str
    mqtt_password: str
    tg_bot_token: str
    tg_chat_id: str
    jwt_secret: str
    jwt_expire_hours: int
    api_host: str
    api_port: int


def load_settings() -> Settings:
    return Settings(
        db_conn=os.getenv("AIRGUARD_DB_CONN", ""),
        mqtt_host=os.getenv("MQTT_HOST", "127.0.0.1"),
        mqtt_port=int(os.getenv("MQTT_PORT", "1883")),
        mqtt_username=os.getenv("MQTT_USERNAME", ""),
        mqtt_password=os.getenv("MQTT_PASSWORD", ""),
        tg_bot_token=os.getenv("TG_BOT_TOKEN", ""),
        tg_chat_id=os.getenv("TG_CHAT_ID", ""),
        jwt_secret=os.getenv("JWT_SECRET", ""),
        jwt_expire_hours=int(os.getenv("JWT_EXPIRE_HOURS", "8")),
        api_host=os.getenv("API_HOST", "0.0.0.0"),
        api_port=int(os.getenv("API_PORT", "8000")),
    )
