from datetime import date
from decimal import Decimal

import pytest

from app import gstin
from app.config import Settings, validate
from app.llm.pricing import cost_usd
from app.money import fmt, to_minor


def test_money_never_uses_floats():
    assert to_minor("1,234.50", "INR") == 123450
    assert to_minor("0.1", "INR") + to_minor("0.2", "INR") == to_minor("0.3", "INR")
    assert to_minor("10.005", "INR") == 1001  # explicit half-up rounding
    assert to_minor("500", "JPY") == 500
    with pytest.raises(TypeError):
        to_minor(0.1, "INR")
    assert fmt(123450, "INR") == "INR 1,234.50"


def test_gstin_checksum_catches_misread_characters():
    assert gstin.is_valid("27AAPFU0939F1ZV")
    assert not gstin.is_valid("27AAPFU0939F1ZX")  # wrong check character
    assert not gstin.is_valid("27AAPFU0938F1ZV")  # one digit misread
    assert not gstin.is_valid("not-a-gstin")


def test_pricing_follows_effective_dates():
    before = cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000, date(2026, 12, 31))
    after = cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000, date(2027, 1, 1))
    assert before == Decimal("4.500000")
    assert after == Decimal("9.000000")
    assert cost_usd("some-unknown-model", 10, 10, date(2026, 10, 19)) is None


def _settings(**overrides) -> Settings:
    base = dict(
        app_env="production", database_url="x", storage_backend="s3", storage_dir=None, s3_bucket="b",
        aws_region="ap-south-1", llm_provider="gemini", llm_model="m", gemini_api_key="k", dev_login=False,
        site_password=None, max_upload_bytes=1, fake_llm_manifest=None, stuck_after_minutes=10,
        queue_backend="sqs", job_queue_url="https://sqs.example/123/q",
        oidc_discovery_url="https://idp.example/.well-known/openid-configuration", oidc_client_id="c",
        oidc_client_secret="s", public_base_url="https://app.example", oidc_logout_url=None,
        session_hours=12, session_idle_minutes=120, trusted_proxy_hops=2,
        encryption_key="k", audit_signing_key="k",
    )
    base.update(overrides)
    return Settings(**base)


def test_production_refuses_dangerous_config():
    validate(_settings())  # a sane production config is fine
    with pytest.raises(RuntimeError, match="DEV_LOGIN"):
        validate(_settings(dev_login=True))
    with pytest.raises(RuntimeError, match="fake"):
        validate(_settings(llm_provider="fake"))
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        validate(_settings(gemini_api_key=None))
    with pytest.raises(RuntimeError, match="AUDIT_SIGNING_KEY"):
        validate(_settings(audit_signing_key=None))


def test_terraforms_placeholder_secret_counts_as_unset(monkeypatch):
    from app.config import _secret
    monkeypatch.setenv("ENCRYPTION_KEY", "not-set")
    assert _secret("ENCRYPTION_KEY") is None
    monkeypatch.setenv("ENCRYPTION_KEY", "real")
    assert _secret("ENCRYPTION_KEY") == "real"


def test_deployed_environments_refuse_unsafe_shortcuts():
    validate(_settings(app_env="staging", dev_login=True, site_password="pw", llm_provider="fake"))
    with pytest.raises(RuntimeError, match="SITE_PASSWORD"):
        validate(_settings(app_env="staging", dev_login=True))
    with pytest.raises(RuntimeError, match="STORAGE_BACKEND=s3"):
        validate(_settings(app_env="staging", storage_backend="local"))
    with pytest.raises(RuntimeError, match="APP_ENV"):
        validate(_settings(app_env="prod"))
    with pytest.raises(RuntimeError, match="real sign-in"):
        validate(_settings(oidc_discovery_url=None))
    with pytest.raises(RuntimeError, match="OIDC_CLIENT_SECRET"):
        validate(_settings(oidc_client_secret=None))
    with pytest.raises(RuntimeError, match="PUBLIC_BASE_URL"):
        validate(_settings(public_base_url="http://app.example"))
    with pytest.raises(RuntimeError, match="QUEUE_BACKEND=sqs"):
        validate(_settings(app_env="staging", queue_backend="inline"))
    with pytest.raises(RuntimeError, match="JOB_QUEUE_URL"):
        validate(_settings(job_queue_url=None))
    validate(_settings(app_env="development", storage_backend="local", llm_provider="fake", dev_login=True,
                       queue_backend="inline", job_queue_url=None))


def test_s3_storage_round_trip():
    import boto3
    from moto import mock_aws

    from app.storage import S3Storage

    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(Bucket="ll-test", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        store = S3Storage("ll-test", client=client)
        store.put("tenants/t1/documents/abc.pdf", b"%PDF-1.4 hello", "application/pdf")
        assert store.get("tenants/t1/documents/abc.pdf") == b"%PDF-1.4 hello"
        assert store.exists("tenants/t1/documents/abc.pdf")
        assert not store.exists("tenants/t1/documents/missing.pdf")
        head = client.head_object(Bucket="ll-test", Key="tenants/t1/documents/abc.pdf")
        assert head["ServerSideEncryption"] == "AES256"


def test_database_url_built_from_parts_survives_special_characters(monkeypatch):
    from urllib.parse import unquote, urlsplit

    from app.config import database_url_from_env

    for var in ["DATABASE_URL", "MIGRATION_DATABASE_URL"]:
        monkeypatch.delenv(var, raising=False)
    password = "p@ss:w/rd%#?&="  # the kind of thing a password generator produces
    monkeypatch.setenv("DB_HOST", "db.example.internal")
    monkeypatch.setenv("MIGRATION_DB_USER", "ledgerline")
    monkeypatch.setenv("MIGRATION_DB_PASSWORD", password)

    url = database_url_from_env("MIGRATION_")
    parts = urlsplit(url.replace("postgresql+psycopg", "postgresql"))
    assert parts.hostname == "db.example.internal" and parts.port == 5432
    assert unquote(parts.password) == password
    assert parts.path == "/ledgerline" and parts.query == "sslmode=require"
    assert database_url_from_env() is None  # app user's parts aren't set

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:y@h/db")
    assert database_url_from_env() == "postgresql+psycopg://x:y@h/db"  # a full URL wins
