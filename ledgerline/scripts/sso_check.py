"""Sign in as Globex's people, the way a browser would, and report what happened (guide Chapter 13).

    docker compose run --rm api python -m scripts.sso_check
    docker compose run --rm api python -m scripts.sso_check --leaver

For each person: type their email on Ledgerline's sign-in page, follow the
redirect to whichever identity provider Ledgerline picks, fill in the
password there, follow the redirect back, and say where they landed (name and
role) or what refused them. Local Keycloak only: the passwords are the local
development ones in deploy/keycloak/README.md.

--leaver also disables ravi@globex.example in Globex's provider (through
Keycloak's admin API) after he has signed in, to show what his existing
Ledgerline session does, then enables him again.

Inside Docker, the addresses a browser would use (localhost:8007,
localhost:8180) are sent to the containers instead (api:8000, keycloak:8180),
with the browser's Host header, so Ledgerline builds the same return address.
"""

import argparse
import html
import re

import httpx

PEOPLE = [
    # (email typed, password, provider account, what it shows)
    ("meera@globex.example", "meera-globex-pw", None, "Globex approver, existing user"),
    ("ravi@globex.example", "ravi-globex-pw", None, "Globex finance, new"),
    ("kiran@globex.example", "kiran-globex-pw", None, "Globex IT admin, new"),
    ("someone@globex.example", "fake-priya-pw", "priya@acme.example", "Globex's provider claiming an Acme address"),
    ("", "meera-local-pw", "meera@globex.example", "Meera through Ledgerline's own sign-in"),
    ("", "priya-local-pw", "priya@acme.example", "Acme clerk, Ledgerline's own sign-in"),
]


class Browser:
    """Follows redirects by hand and keeps cookies per host (as a browser does, even for "localhost")."""

    def __init__(self, rewrites: dict[str, str]):
        self.http = httpx.Client(follow_redirects=False, timeout=20)
        self.rewrites = rewrites
        self.jar: dict[str, dict[str, str]] = {}

    def request(self, method: str, url: str, **kw) -> httpx.Response:
        # The browser's view: cookies and the Host header belong to the address
        # it thinks it's talking to (localhost:8007), whatever we connect to.
        host = httpx.URL(url).netloc.decode()
        target = self.rewrites.get(host)
        if target:
            url = url.replace(f"//{host}", f"//{target}", 1)
        cookies = self.jar.setdefault(host, {})
        headers = {"Host": host}
        if cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        r = self.http.request(method, url, headers=headers, **kw)
        for raw in r.headers.get_list("set-cookie"):
            name, _, rest = raw.partition("=")
            value = rest.split(";", 1)[0]
            if "max-age=0" in raw.lower() or "1970" in raw:
                cookies.pop(name, None)
            else:
                cookies[name] = value
        return r


def _text(page: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


def sign_in(app: str, rewrites: dict, typed: str, password: str, account: str | None) -> tuple[Browser, str]:
    b = Browser(rewrites)
    r = b.request("GET", f"{app}/auth/login", params={"email": typed} if typed else {})
    if r.status_code != 303:
        alert = re.search(r'role="alert">([^<]+)<', r.text)
        return b, f"Ledgerline refused: {html.unescape(alert.group(1)) if alert else r.status_code}"
    location = r.headers["location"]
    realm = re.search(r"/realms/([^/]+)/", location).group(1)
    r = b.request("GET", location)
    form = re.search(r'action="([^"]+)"', r.text)
    if not form:
        return b, f"[{realm}] no sign-in form"
    r = b.request("POST", html.unescape(form.group(1)),
                  data={"username": account or typed, "password": password, "credentialId": ""})
    if r.status_code != 302:
        error = re.search(r'kc-feedback-text[^"]*"[^>]*>\s*([^<]+?)\s*<', r.text)
        reason = html.unescape(error.group(1)) if error else f"HTTP {r.status_code}"
        return b, f"[{realm}] the provider refused: {reason}"
    r = b.request("GET", r.headers["location"])
    if r.status_code == 303:
        page = b.request("GET", app + r.headers["location"])
        who = re.search(r"<span>([^<]+ · [a-z]+)</span>", page.text)
        return b, f"[{realm}] signed in as {who.group(1) if who else '?'}"
    alert = re.search(r'role="alert">([^<]+)<', r.text)
    return b, f"[{realm}] Ledgerline refused (HTTP {r.status_code}): " + \
        (html.unescape(alert.group(1)) if alert else _text(r.text)[:150])


def keycloak_set_enabled(base: str, email: str, enabled: bool) -> None:
    """Keycloak's admin API, as its admin console would call it (local admin / admin)."""
    host = {"Host": "localhost:8180"}  # tokens are issued for, and checked against, its public name
    token = httpx.post(f"{base}/realms/master/protocol/openid-connect/token", headers=host,
                       data={"grant_type": "password", "client_id": "admin-cli", "username": "admin",
                             "password": "admin"}).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}", **host}
    user = httpx.get(f"{base}/admin/realms/globex/users", params={"email": email, "exact": "true"},
                     headers=auth).json()[0]
    httpx.put(f"{base}/admin/realms/globex/users/{user['id']}", json={"enabled": enabled},
              headers=auth).raise_for_status()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--app", default="http://localhost:8007", help="Ledgerline as your browser sees it")
    parser.add_argument("--rewrite", action="append", default=None,
                        help="HOST:PORT=HOST:PORT, for addresses a browser outside Docker would use")
    parser.add_argument("--keycloak", default="http://keycloak:8180", help="for --leaver: Keycloak's admin API")
    parser.add_argument("--leaver", action="store_true")
    args = parser.parse_args()
    rewrites = dict(item.split("=", 1) for item in (args.rewrite if args.rewrite is not None
                                                     else ["localhost:8180=keycloak:8180", "localhost:8007=api:8000"]))
    if args.leaver:
        browser, result = sign_in(args.app, rewrites, "ravi@globex.example", "ravi-globex-pw", None)
        print(f"ravi signs in:                          {result}")
        keycloak_set_enabled(args.keycloak, "ravi@globex.example", False)
        print("Globex's IT disables ravi in their provider.")
        code = browser.request("GET", f"{args.app}/invoices").status_code
        print(f"ravi's open Ledgerline session, /invoices: HTTP {code} ({'still in' if code == 200 else 'out'})")
        print(f"ravi signs in again:                    {sign_in(args.app, rewrites, 'ravi@globex.example', 'ravi-globex-pw', None)[1]}")
        keycloak_set_enabled(args.keycloak, "ravi@globex.example", True)
        print("(ravi enabled again)")
        return
    for typed, password, account, what in PEOPLE:
        label = f"{account or typed} ({what})"
        print(f"{label:<70} {sign_in(args.app, rewrites, typed, password, account)[1]}")


if __name__ == "__main__":
    main()
