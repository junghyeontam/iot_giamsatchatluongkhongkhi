"""SQL Server engine & session management with retry backoff (Section 8.7)."""

import logging
import time
from typing import Callable, Optional, TypeVar
from urllib.parse import quote_plus

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..health import SystemHealth

logger = logging.getLogger(__name__)

# Spec Section 8.7: retry up to 5 times with backoff 1, 2, 4, 8, 16 seconds
DB_RETRY_BACKOFFS = (1, 2, 4, 8, 16)

T = TypeVar("T")


def build_engine(conn_str: str) -> Engine:
    """Create a SQLAlchemy 2.x engine from either an ODBC string or a SQLAlchemy URL."""
    if not conn_str:
        raise ValueError("AIRGUARD_DB_CONN is empty; configure it in backend/.env")

    if "://" in conn_str:
        url = conn_str
    else:
        url = f"mssql+pyodbc:///?odbc_connect={quote_plus(conn_str)}"

    kwargs = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


class Database:
    """Wraps SQLAlchemy sessionmaker with Section 8.7 retry backoff and health tracking."""

    def __init__(
        self,
        engine: Engine,
        health: SystemHealth,
        backoffs: tuple[float, ...] = DB_RETRY_BACKOFFS,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.engine = engine
        self.health = health
        self.backoffs = backoffs
        self._sleep = sleep_fn
        self.session_factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    def ping(self) -> bool:
        """Quick check without full backoff, updating health state."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            self.health.set_db("up")
            return True
        except SQLAlchemyError as exc:
            logger.warning("SQL Server ping failed: %s", exc)
            self.health.set_db("down")
            return False

    def execute_with_retry(self, fn: Callable[[Session], T]) -> T:
        """Execute DB work with up to 5 retries (1, 2, 4, 8, 16s) on connection errors."""
        last_exc: Optional[Exception] = None
        total_attempts = len(self.backoffs) + 1

        for attempt in range(total_attempts):
            session = self.session_factory()
            try:
                result = fn(session)
                session.commit()
                self.health.set_db("up")
                return result
            except OperationalError as exc:
                session.rollback()
                last_exc = exc
                if attempt < len(self.backoffs):
                    delay = self.backoffs[attempt]
                    logger.warning(
                        "SQL Server error (attempt %d/%d), retrying in %ss: %s",
                        attempt + 1,
                        total_attempts,
                        delay,
                        exc,
                    )
                    self._sleep(delay)
                else:
                    logger.error(
                        "SQL Server unavailable after %d retries; setting db=down: %s",
                        len(self.backoffs),
                        exc,
                    )
                    self.health.set_db("down")
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        assert last_exc is not None
        raise last_exc

    def run_once(self, fn: Callable[[Session], T]) -> T:
        """Execute DB work once (used by API endpoints to fail fast if DB is down)."""
        session = self.session_factory()
        try:
            result = fn(session)
            session.commit()
            self.health.set_db("up")
            return result
        except OperationalError:
            session.rollback()
            self.health.set_db("down")
            raise
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
