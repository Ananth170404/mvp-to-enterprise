"""Test setup: SQLite, a temp storage folder, and the fake LLM provider.

Settings are read from the environment at import time, so the environment is
set before anything from `app` is imported.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="ledgerline-tests-"))
GENERATED = TMP / "generated"

# Tests run on what this file sets, never on the machine's settings. Every
# variable the app reads is cleared first: inside `docker compose run` the
# stack's settings (the real queue, a RATE_LIMITS override, a fake-model delay)
# made 31 tests fail on a laptop that pass in CI (guide 14, part 2). Also: no
# telemetry anywhere (real exporters would take over the global OpenTelemetry
# providers the tests use to check spans).
_READ_BY_APP = set(re.findall(r'os\.(?:getenv|environ\.get)\("([A-Z0-9_]+)"',
                              "".join(p.read_text(encoding="utf-8") for p in (ROOT / "app").rglob("*.py"))))
for name in list(os.environ):
    if name in _READ_BY_APP or name.startswith(("OTEL_", "MIGRATION_", "DB_", "OIDC_", "MCP_", "LLM_", "AGENT_")) \
            or name in ("DATABASE_URL", "ENCRYPTION_KEY", "AUDIT_SIGNING_KEY", "SENTRY_DSN"):
        os.environ.pop(name)

os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite:///{TMP / 'test.db'}",
        "STORAGE_DIR": str(TMP / "storage"),
        "LLM_PROVIDER": "fake",
        "LLM_MODEL": "gemini-3.5-flash-lite",
        "FAKE_LLM_MANIFEST": str(GENERATED / "manifest.json"),
        "DEV_LOGIN": "true",
    }
)

# Generate a fixed synthetic dataset once for the whole test run.
subprocess.run(
    [sys.executable, "-m", "scripts.generate_invoices", "--count", "30", "--seed", "7", "--out", str(GENERATED)],
    cwd=ROOT, check=True, capture_output=True,
)

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402,F401  (import routes once)
from app.models import Tenant, User  # noqa: E402
from app.purchase_orders import import_csv  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = SessionLocal()
    acme = Tenant(name="Acme Manufacturing Pvt Ltd", tax_id="33AABCA1234D1ZK", plan="pro")
    globex = Tenant(name="Globex Retail LLP", tax_id="29AAGFG5678H1ZW", plan="pro")
    session.add_all([acme, globex])
    session.flush()
    users = {
        "clerk": User(tenant_id=acme.id, email="priya@acme.example", name="Priya", role="clerk"),
        "approver": User(tenant_id=acme.id, email="arjun@acme.example", name="Arjun", role="approver"),
        "other_tenant": User(tenant_id=globex.id, email="meera@globex.example", name="Meera", role="approver"),
    }
    session.add_all(users.values())
    session.flush()
    import_csv(session, acme.id, None, (GENERATED / "purchase_orders.csv").read_text())
    session.commit()
    yield session, users
    session.close()


@pytest.fixture()
def manifest() -> list[dict]:
    return json.loads((GENERATED / "manifest.json").read_text())["invoices"]
