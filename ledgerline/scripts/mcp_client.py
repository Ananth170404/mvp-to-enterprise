"""Talk to Ledgerline's MCP server the way an outside agent would (guide Chapter 10).

  1. Call it with no token: 401, and a pointer to its OAuth metadata (RFC 9728),
     which names the identity provider to get a token from.
  2. Sign in with the OAuth device flow: this prints a link and a code; open it
     in your browser and sign in as a Ledgerline user (e.g. priya@acme.example).
  3. Use the tools: list invoices in review, read one, optionally start the
     exception agent on it and wait for its recommendation.

    docker compose run --rm api python -m scripts.mcp_client
    docker compose run --rm api python -m scripts.mcp_client --start
    docker compose run --rm api python -m scripts.mcp_client --client ledgerline-mcp-readonly --start

The token is kept in memory only and never printed: it's a credential.
"""

import argparse
import asyncio
import base64
import json
import sys
import time
from urllib.parse import urlsplit

import httpx


def discover(mcp_url: str) -> dict:
    r = httpx.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                   headers={"Accept": "application/json, text/event-stream"}, timeout=10)
    print(f"1. Without a token: HTTP {r.status_code}")
    challenge = r.headers.get("www-authenticate", "")
    print(f"   WWW-Authenticate: {challenge[:160]}")
    metadata_url = next((part.split("=", 1)[1].strip('"') for part in challenge.replace(",", " ").split()
                         if part.startswith("resource_metadata=")), None)
    if not metadata_url:
        sys.exit("   No resource metadata advertised; is MCP auth configured?")
    # The advertised URL uses the public host name; fetch it through the same host we used.
    path = metadata_url.split("/.well-known/", 1)[1]
    parts = urlsplit(mcp_url)
    meta = httpx.get(f"{parts.scheme}://{parts.netloc}/.well-known/{path}", timeout=10).json()
    print(f"   Protected resource metadata: resource={meta.get('resource')}, "
          f"authorization_servers={meta.get('authorization_servers')}")
    return meta


def device_login(keycloak: str, realm: str, client_id: str) -> str:
    base = f"{keycloak}/realms/{realm}/protocol/openid-connect"
    r = httpx.post(f"{base}/auth/device", data={"client_id": client_id, "scope": "openid"}, timeout=10)
    r.raise_for_status()
    d = r.json()
    print(f"\n2. Sign in as client {client_id!r}. Open this in your browser and sign in:")
    print(f"     {d.get('verification_uri_complete') or d['verification_uri']}")
    print(f"   (code {d['user_code']}; waiting up to {d.get('expires_in', 600) // 60} minutes)")
    interval, deadline = d.get("interval", 5), time.monotonic() + d.get("expires_in", 600)
    while time.monotonic() < deadline:
        time.sleep(interval)
        t = httpx.post(f"{base}/token", data={"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                              "device_code": d["device_code"], "client_id": client_id}, timeout=10)
        body = t.json()
        if t.status_code == 200:
            claims = json.loads(base64.urlsafe_b64decode(body["access_token"].split(".")[1] + "=="))
            print(f"   Signed in. Access token (not shown): aud={claims.get('aud')}, azp={claims.get('azp')}, "
                  f"expires in {claims['exp'] - int(time.time())} s")
            return body["access_token"]
        if body.get("error") == "slow_down":
            interval += 5
        elif body.get("error") != "authorization_pending":
            sys.exit(f"   Sign-in failed: {body.get('error')}: {body.get('error_description')}")
    sys.exit("   Timed out waiting for sign-in.")


async def use_tools(mcp_url: str, token: str, start: bool) -> None:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async def call(client, name, args=None):
        result = await client.call_tool(name, args or {})
        return json.loads(result.content[0].text)

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http:
        async with Client(streamable_http_client(mcp_url, http_client=http)) as client:
            print(f"\n3. Connected (protocol {client.protocol_version}).")
            tools = (await client.list_tools()).tools
            print(f"   Tools: {', '.join(t.name for t in tools)}")
            listed = await call(client, "list_invoices_needing_review", {"limit": 5})
            if "error" in listed:
                sys.exit(f"   {listed['error']}")
            print(f"   Invoices needing review: {len(listed['invoices'])}")
            for inv in listed["invoices"]:
                print(f"     {inv['invoice_id']}  {inv['invoice_number'] or '-':<22} {inv['vendor_name'] or '-':<34} "
                      f"errors: {', '.join(inv['flags']) or 'none'}")
            flagged = [i for i in listed["invoices"] if i["flags"]] or listed["invoices"]
            if not flagged:
                return
            target = flagged[0]["invoice_id"]
            detail = await call(client, "get_invoice", {"invoice_id": target})
            print(f"   get_invoice({target[:8]}…): {detail.get('vendor_name')}, PO {detail.get('po_number')}, "
                  f"flags {[f['code'] for f in detail.get('flags', [])]}")
            if not start:
                return
            started = await call(client, "start_agent_run", {"invoice_id": target})
            if "error" in started:
                print(f"   start_agent_run refused: {started['error']}")
                return
            print(f"   start_agent_run: run {started['run_id']} queued; waiting for it…")
            for _ in range(60):
                await asyncio.sleep(5)
                run = await call(client, "get_agent_run", {"run_id": started["run_id"]})
                print(f"     {run['status']}: {run['model_calls']} model call(s), ${run['cost_usd']}")
                if run["status"] not in {"queued", "running"}:
                    if run.get("outcome"):
                        print(f"   Recommendation: {run['outcome']['recommendation']}: {run['outcome']['summary']}")
                    if run["pending_proposals"]:
                        print("   It's waiting for a person: open the run in Ledgerline to decide.")
                    return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client", default="ledgerline-mcp-cli")
    parser.add_argument("--start", action="store_true", help="start the exception agent on a flagged invoice")
    parser.add_argument("--mcp-url", default="http://mcp:8008/mcp")
    parser.add_argument("--keycloak", default="http://keycloak:8180")
    parser.add_argument("--realm", default="ledgerline")
    args = parser.parse_args()

    discover(args.mcp_url)
    token = device_login(args.keycloak, args.realm, args.client)
    asyncio.run(use_tools(args.mcp_url, token, args.start))


if __name__ == "__main__":
    main()
