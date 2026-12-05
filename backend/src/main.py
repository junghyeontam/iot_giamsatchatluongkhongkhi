"""FastAPI entry point for AirGuard IoT backend (REST + WebSocket + MQTT + Background workers)."""

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import threading
from typing import Optional

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .api.auth import decode_access_token
from .api.routes import router as api_router
from .commands.service import CommandService
from .config import Settings, load_settings
from .data.db import Database, build_engine
from .health import SystemHealth
from .ingest.mqtt_worker import MqttIngestWorker
from .notify.telegram_worker import TelegramWorker
from .processing.service import ProcessingService
from .realtime.ws_manager import WebSocketManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(
    settings: Optional[Settings] = None,
    db: Optional[Database] = None,
    enable_workers: bool = True,
) -> FastAPI:
    cfg = settings or load_settings()
    health = db.health if db is not None else SystemHealth()
    ws_manager = WebSocketManager()

    health.set_change_callback(
        lambda snap: ws_manager.broadcast_sync({"type": "system", **snap})
    )

    if db is None:
        engine = build_engine(cfg.db_conn)
        db = Database(engine=engine, health=health)

    processing = ProcessingService(db=db, health=health, broadcast=ws_manager.broadcast_sync)

    mqtt_holder: list[Optional[MqttIngestWorker]] = [None]

    def _publish(topic: str, payload: dict, qos: int = 1, retain: bool = False) -> bool:
        worker = mqtt_holder[0]
        if worker is None:
            return False
        return worker.publish_json(topic, payload, qos=qos, retain=retain)

    commands = CommandService(
        db=db,
        publish=_publish,
        broadcast=ws_manager.broadcast_sync,
    )

    mqtt_worker = MqttIngestWorker(
        host=cfg.mqtt_host,
        port=cfg.mqtt_port,
        username=cfg.mqtt_username,
        password=cfg.mqtt_password,
        db=db,
        health=health,
        on_telemetry=processing.handle_telemetry,
        on_status=processing.handle_status,
        on_ack=commands.handle_ack,
        on_config_ack=commands.handle_config_ack,
    )
    mqtt_holder[0] = mqtt_worker

    telegram_worker = TelegramWorker(
        db=db,
        health=health,
        bot_token=cfg.tg_bot_token,
        chat_id=cfg.tg_chat_id,
        poll_interval_seconds=0.5,
        send_interval_seconds=0.8,
        command_service=commands,
    )

    stop_monitor = threading.Event()

    def _monitor_loop() -> None:
        while not stop_monitor.is_set():
            try:
                if db.ping():
                    if health.buffered_count() > 0:
                        processing.flush_buffered_telemetry()
                    processing.check_offline_devices()
            except Exception:
                logger.exception("Error in background monitor loop")
            stop_monitor.wait(5.0)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ws_manager.set_event_loop(asyncio.get_running_loop())
        db.ping()
        monitor_thread: Optional[threading.Thread] = None
        if enable_workers:
            mqtt_worker.start()
            telegram_worker.start()
            stop_monitor.clear()
            monitor_thread = threading.Thread(
                target=_monitor_loop, name="offline-db-monitor", daemon=True
            )
            monitor_thread.start()
        try:
            yield
        finally:
            if enable_workers:
                stop_monitor.set()
                mqtt_worker.stop()
                telegram_worker.stop()
                if monitor_thread is not None:
                    monitor_thread.join(timeout=3)

    app = FastAPI(title="AirGuard IoT Backend", version="1.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.health = health
    app.state.db = db
    app.state.ws = ws_manager
    app.state.processing = processing
    app.state.commands = commands
    app.state.mqtt = mqtt_worker
    app.state.telegram = telegram_worker

    app.include_router(api_router)

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket, token: Optional[str] = Query(default=None)):
        """WebSocket endpoint using query string ?token=<jwt> (Section 10)."""
        user = decode_access_token(token or "", app.state.settings.jwt_secret)
        if user is None:
            await websocket.close(code=1008)
            return

        await ws_manager.connect(websocket)
        try:
            # Push initial system status snapshot immediately upon connect
            await websocket.send_json({"type": "system", **health.snapshot()})
            while True:
                # Keep connection alive; ignore client pings/messages
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            ws_manager.disconnect(websocket)

    # Serve static dashboard if directory exists (LAN convenience, no extra web server required)
    dashboard_dir = Path(__file__).resolve().parent.parent.parent / "dashboard"
    if dashboard_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dashboard_dir), html=True), name="dashboard")

    return app


def get_app() -> FastAPI:
    return create_app()


if __name__ == "__main__":
    import uvicorn

    cfg = load_settings()
    uvicorn.run("src.main:get_app", factory=True, host=cfg.api_host, port=cfg.api_port, reload=False)
