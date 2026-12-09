"""The MCP server (Chapter 10), end to end over HTTP in-process: OAuth bearer
tokens (signed here with a test key standing in for the identity provider),
the client allow-list, the user link, tenant isolation, and the tools."""

import json
import time

import anyio
import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import mcp_server
from tests.helpers import client_for, first, upload
from tests.test_flow import invoice_from

ISSUER = "http://localhost:8180/realms/ledgerline"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
URL = "http://localhost:8008/mcp"


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    monkeypatch.setattr(mcp_server.provider, "config", lambda: {"issuer": ISSUER, "jwks_uri": "unused"})
    monkeypatch.setattr(mcp_server.provider, "key_for", lambda token: KEY.public_key())


def token(sub: str, client: str = "ledgerline-mcp-cli", aud: str = "ledgerline-mcp", issuer: str = ISSUER,
          key=KEY, exp: int = 300) -> str:
    now = int(time.time())
    return jwt.encode({"iss": issuer, "sub": sub, "aud": aud, "azp": client, "iat": now, "exp": now + exp,
                       "scope": "openid"}, key, algorithm="RS256")


def link(session, user, sub: str) -> None:
    user.oidc_subject = f"{ISSUER}|{sub}"
    session.commit()


def call(bearer: str | None, tool: str, args: dict | None = None):
    async def go():
        headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
        asgi = mcp_server.build_app()  # a session manager runs once per app
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=asgi), headers=headers,
                                      base_url="http://localhost:8008") as http:
            async with mcp_server.mcp.session_manager.run():
                async with Client(streamable_http_client(URL, http_client=http)) as client:
                    if tool == "__list__":
                        return [t.name for t in (await client.list_tools()).tools]
                    result = await client.call_tool(tool, args or {})
                    return json.loads(result.content[0].text)
    return anyio.run(go)


def raw_post(headers: dict) -> httpx2.Response:
    async def go():
        asgi = mcp_server.build_app()
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=asgi),
                                      base_url="http://localhost:8008") as http:
            async with mcp_server.mcp.session_manager.run():
                return await http.post("/mcp", headers={"Content-Type": "application/json",
                                                        "Accept": "application/json, text/event-stream", **headers},
                                       json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    return anyio.run(go)


def test_no_token_gets_401_pointing_at_the_metadata(db):
    r = raw_post({})
    assert r.status_code == 401
    assert "oauth-protected-resource" in r.headers.get("www-authenticate", "")


@pytest.mark.parametrize("bad", [
    {"aud": "some-other-app"},
    {"issuer": "https://evil.example/realms/ledgerline"},
    {"client": "unknown-client"},
    {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},
    {"exp": -60},
])
def test_bad_tokens_are_refused(db, bad):
    session, users = db
    link(session, users["clerk"], "priya")
    assert raw_post({"Authorization": f"Bearer {token('priya', **bad)}"}).status_code == 401


def test_dns_rebinding_is_refused(db):
    session, users = db
    link(session, users["clerk"], "priya")
    r = raw_post({"Authorization": f"Bearer {token('priya')}", "Host": "attacker.example"})
    assert r.status_code in (403, 421)


def test_tools_work_as_the_signed_in_user(db, manifest):
    session, users = db
    link(session, users["clerk"], "priya")
    inv = invoice_from(upload(client_for(users["clerk"]), first(manifest, "po_mismatch")), session)
    t = token("priya")
    names = call(t, "__list__")
    assert {"list_invoices_needing_review", "get_invoice", "start_agent_run", "get_agent_run"} <= set(names)
    assert not {"propose_field_correction", "propose_vendor_email", "finish", "approve_invoice"} & set(names)
    listed = call(t, "list_invoices_needing_review")["invoices"]
    assert inv.id in [i["invoice_id"] for i in listed]
    got = call(t, "get_invoice", {"invoice_id": inv.id})
    assert got["po_number"] == inv.po_number and any(f["code"].startswith("po_") for f in got["flags"])


def test_other_tenants_data_is_invisible(db, manifest):
    session, users = db
    link(session, users["other_tenant"], "meera")
    inv = invoice_from(upload(client_for(users["clerk"]), first(manifest, "clean")), session)
    t = token("meera")
    assert call(t, "list_invoices_needing_review")["invoices"] == []
    assert call(t, "get_invoice", {"invoice_id": inv.id}) == {"error": "Invoice not found."}


def test_an_unlinked_identity_gets_nothing(db):
    assert "isn't linked" in call(token("stranger"), "list_invoices_needing_review")["error"]


def test_the_read_only_client_cannot_start_runs(db, manifest):
    session, users = db
    link(session, users["clerk"], "priya")
    inv = invoice_from(upload(client_for(users["clerk"]), first(manifest, "po_mismatch")), session)
    ro = token("priya", client="ledgerline-mcp-readonly")
    assert call(ro, "get_invoice", {"invoice_id": inv.id})["invoice_id"] == inv.id
    assert "read-only" in call(ro, "start_agent_run", {"invoice_id": inv.id})["error"]


def test_start_an_agent_run_over_mcp(db, manifest):
    session, users = db
    link(session, users["clerk"], "priya")
    inv = invoice_from(upload(client_for(users["clerk"]), first(manifest, "po_mismatch")), session)
    t = token("priya")
    started = call(t, "start_agent_run", {"invoice_id": inv.id})
    assert "run_id" in started, started
    run = call(t, "get_agent_run", {"run_id": started["run_id"]})
    # Tests run jobs inline, so with the checklist agent it's already done.
    assert run["status"] == "succeeded" and run["outcome"]["recommendation"] == "hold"
