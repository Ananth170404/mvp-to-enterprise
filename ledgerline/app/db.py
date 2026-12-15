import logging
import threading
import time
from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


# Postgres only; SQLite (tests) has its own pool.
_POSTGRES = settings.database_url.startswith("postgresql")
engine = create_engine(
    settings.database_url, pool_pre_ping=True,
    **({"pool_size": settings.db_pool_size, "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout,
        # A database that stops answering (dropped packets, a network
        # partition) must fail, not hang: without these, requests waited until
        # the client gave up (30 s), and nothing ever failed, so nothing could
        # react (guide 11, drill A). libpq settings: give up connecting after
        # 3 s; drop a connection whose sent data isn't acknowledged within 5 s.
        "connect_args": {"connect_timeout": 3, "tcp_user_timeout": 5000,
                         "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 5, "keepalives_count": 3}}
       if _POSTGRES else {}),
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


# ---------------------------------------------------------------- an unreachable database (Chapter 11)
#
# When the database can't be reached, every request would spend seconds
# finding that out (a name lookup for a host that's gone, a connection
# timeout) and then fail anyway. After one such failure, the next few seconds
# of requests fail at once instead: 503, "try again shortly". Then requests
# try the database again. (The same idea as the model circuit breaker in
# Chapter 9, with a fixed cool-down.)

log = logging.getLogger("ledgerline.db")
UNAVAILABLE_COOLDOWN_SECONDS = 5.0
_unavailable_until = 0.0  # 0: closed (no known problem)
_probing = False          # one request is checking whether it's back
_lock = threading.Lock()


class DatabaseUnavailable(Exception):
    """The database was unreachable a moment ago; fail fast instead of waiting again."""


def mark_unavailable(reason: str) -> None:
    global _unavailable_until, _probing
    with _lock:
        first = _unavailable_until == 0.0
        _unavailable_until = time.monotonic() + UNAVAILABLE_COOLDOWN_SECONDS
        _probing = False
    if first:
        log.warning("Database unreachable: %s; failing fast, checking every %.0f s", reason,
                    UNAVAILABLE_COOLDOWN_SECONDS, extra={"event": "db_unavailable"})


def database_unavailable() -> bool:
    return _unavailable_until != 0.0


def reset_unavailable() -> None:
    global _unavailable_until, _probing
    with _lock:
        was_down = _unavailable_until != 0.0
        _unavailable_until, _probing = 0.0, False
    if was_down:
        log.warning("Database reachable again", extra={"event": "db_available"})


def _take_probe() -> bool:
    """After the cool-down, exactly one request checks the database (half-open);
    everyone else keeps failing fast until it reports back. Without this, every
    request arriving during the check also waited on it: about 8 s each on
    Docker Desktop, where looking up a stopped container's name is slow (drill A)."""
    global _probing
    with _lock:
        if _unavailable_until == 0.0:
            return False
        if _probing or time.monotonic() < _unavailable_until:
            raise DatabaseUnavailable()
        _probing = True
        return True


def database_reachable() -> bool:
    """A cheap check, for the worker before it takes a job."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 (any failure means "not now")
        return False


def get_session() -> Iterator[Session]:
    if _take_probe():
        if database_reachable():
            reset_unavailable()
        else:
            mark_unavailable("still unreachable")
            raise DatabaseUnavailable()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


# ---------------------------------------------------------------- tenant context (Chapter 7)
#
# In Postgres, row-level security (migration 0005) shows the app's database
# user only the rows whose tenant_id equals the setting app.tenant_id. So
# every transaction must say which tenant it's working for:
#
#     set_tenant(session, user.tenant_id)      # done for you by auth.current_user
#
# The setting is transaction-local (set_config(..., true)): it ends with the
# transaction, so a pooled connection never carries one request's tenant into
# the next. Without it, queries see no tenant rows at all: forgetting fails
# closed, not open. (SQLite, used by the tests, has no row-level security; the
# Postgres behaviour is checked by scripts/rls_check.py, in CI.)

TENANT_KEY = "tenant_id"
_SET = text("SELECT set_config('app.tenant_id', :tenant, true)")


def set_tenant(session: Session, tenant_id: str | None) -> None:
    """Scope this session's transactions to one tenant (or to none)."""
    session.info[TENANT_KEY] = tenant_id
    if session.in_transaction() and session.bind is not None and session.bind.dialect.name == "postgresql":
        session.execute(_SET, {"tenant": tenant_id or ""})


@event.listens_for(Session, "after_begin")
def _apply_tenant(session: Session, transaction, connection) -> None:
    if connection.dialect.name == "postgresql":
        connection.execute(_SET, {"tenant": session.info.get(TENANT_KEY) or ""})


def tenant_scope(connection, tenant_id: str) -> None:
    """The same, for code using a Connection directly (scripts, the drill)."""
    if connection.dialect.name == "postgresql":
        connection.execute(_SET, {"tenant": tenant_id})
