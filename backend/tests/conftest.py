"""Shared pytest fixtures using an in-memory SQLite database and FastAPI TestClient."""

from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src.api.auth import create_access_token, hash_password
from src.config import Settings
from src.data import repository as repo
from src.data.db import Database
from src.data.models import Base, utcnow
from src.health import SystemHealth
from src.ingest.auth import hash_device_token
from src.main import create_app


@dataclass
class TestEnv:
    app: Any
    client: TestClient
    db: Database
    health: SystemHealth
    published: list[tuple[str, dict, int, bool]]
    admin_headers: dict[str, str]
    viewer_headers: dict[str, str]
    admin_token: str
    viewer_token: str
    device_id: str
    device_token: str


@pytest.fixture
def env() -> TestEnv:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)

    health = SystemHealth()
    db = Database(engine=engine, health=health, backoffs=(0.01, 0.01), sleep_fn=lambda _s: None)

    settings = Settings(
        db_conn="sqlite://",
        mqtt_host="127.0.0.1",
        mqtt_port=1883,
        mqtt_username="",
        mqtt_password="",
        tg_bot_token="",
        tg_chat_id="",
        jwt_secret="test-jwt-secret-key-not-for-production",
        jwt_expire_hours=8,
        api_host="127.0.0.1",
        api_port=8000,
    )

    app = create_app(settings=settings, db=db, enable_workers=False)

    published: list[tuple[str, dict, int, bool]] = []

    def fake_publish(topic: str, payload: dict, qos: int = 1, retain: bool = False) -> bool:
        published.append((topic, payload, qos, retain))
        return True

    app.state.commands._publish = fake_publish
    app.state.commands.cmd_retry_seconds = 0.05
    app.state.commands.cmd_timeout_seconds = 0.12
    app.state.commands.config_wait_seconds = 0.15

    device_id = "esp32-01"
    device_token = "unit-test-device-token-123"

    def _seed(session):
        admin = repo.create_user(session, "admin", hash_password("admin123"), "admin")
        viewer = repo.create_user(session, "viewer", hash_password("viewer123"), "viewer")
        dev = repo.create_device(
            session,
            device_id=device_id,
            name="Phong lab",
            location="Tang 3",
            token_hash=hash_device_token(device_token),
            warn_level=300,
            danger_level=400,
        )
        dev.is_online = True
        dev.last_seen_at = utcnow()
        return admin.id, viewer.id

    admin_id, viewer_id = db.run_once(_seed)

    admin_token = create_access_token(admin_id, "admin", "admin", settings.jwt_secret)
    viewer_token = create_access_token(viewer_id, "viewer", "viewer", settings.jwt_secret)

    with TestClient(app) as client:
        yield TestEnv(
            app=app,
            client=client,
            db=db,
            health=health,
            published=published,
            admin_headers={"Authorization": f"Bearer {admin_token}"},
            viewer_headers={"Authorization": f"Bearer {viewer_token}"},
            admin_token=admin_token,
            viewer_token=viewer_token,
            device_id=device_id,
            device_token=device_token,
        )
