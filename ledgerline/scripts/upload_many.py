"""Upload a batch of fresh synthetic invoices, to make work for the workers (guide Chapter 6).

    # local stack
    docker compose run --rm api python -m scripts.upload_many --count 20 --url http://api:8000

    # staging (the site password is read from the environment, never from the command line)
    docker compose run --rm -e SITE_PASSWORD api python -m scripts.upload_many --count 40 --url https://xxxx.cloudfront.net

Each run generates NEW invoices (a random seed), because uploading the same
file twice is, by design, the same invoice (app/main.py). It signs in with
the development login, so it only works where DEV_LOGIN is on: local
development (and staging before Chapter 7 turned the dev login off there). Uploads are quick; the extraction happens later, on
the workers, which is the point.

Chapter 12 adds:
  --duplicates N   send N of the files a second time (answered without a model call)
  --parallel N     send N uploads at a time (two uploads racing for the last
                   invoice of a plan must not both get it)
  --keep-going     don't stop at the first refused upload; count the answers
                   (a trial tenant past its plan's limit gets 402)
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--email", default="priya@acme.example", help="which seeded user uploads")
    parser.add_argument("--duplicates", type=int, default=0, help="re-send this many of the files")
    parser.add_argument("--keep-going", action="store_true", help="count refusals instead of stopping")
    parser.add_argument("--parallel", type=int, default=1, help="uploads in flight at once")
    args = parser.parse_args()

    out = Path(tempfile.mkdtemp(prefix="ll-upload-"))
    seed = random.randint(1000, 10**9)  # noqa: S311 (not security-sensitive)
    subprocess.run([sys.executable, "-m", "scripts.generate_invoices", "--count", str(args.count),
                    "--seed", str(seed), "--out", str(out)], check=True, capture_output=True)
    files = [out / item["file"] for item in json.loads((out / "manifest.json").read_text())["invoices"]]

    password = os.getenv("SITE_PASSWORD")
    auth = ("ledgerline", password) if password else None  # HTTP Basic: any username, the site password
    with httpx.Client(base_url=args.url.rstrip("/"), auth=auth, timeout=30, follow_redirects=False) as client:
        page = client.get("/login")
        page.raise_for_status()
        match = re.search(r'value="([0-9a-f-]{36})"[^<]*>\s*[^<]*<span class="muted">[^<]*' + re.escape(args.email), page.text)
        if not match:
            sys.exit(f"No user {args.email} on the sign-in page. Is DEV_LOGIN on, and the demo data seeded?")
        if client.post("/login", data={"user_id": match.group(1)}).status_code != 303:
            sys.exit("Sign-in failed.")
        # Every form carries a CSRF token tied to the session (Chapter 8); read it like a browser would.
        token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', client.get("/invoices").text)
        if not token:
            sys.exit("No CSRF token on /invoices.")

        sends = files + files[:args.duplicates]
        answers: dict[int, int] = {}
        first_refusal = None
        started = time.monotonic()

        def send(path: Path) -> httpx.Response:
            return client.post("/invoices", data={"csrf_token": token.group(1)},
                               files={"file": (path.name, path.read_bytes())})

        with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
            responses = list(pool.map(send, sends))
        for i, response in enumerate(responses, 1):
            answers[response.status_code] = answers.get(response.status_code, 0) + 1
            if response.status_code != 303:
                if not args.keep_going:
                    sys.exit(f"Upload {i} failed: HTTP {response.status_code} {response.text[:200]}")
                first_refusal = first_refusal or f"upload {i}: HTTP {response.status_code} {response.text[:200]}"
        elapsed = time.monotonic() - started
    print(f"Sent {len(sends)} uploads ({len(files)} new, {len(sends) - len(files)} repeats) in {elapsed:.1f} s "
          f"({elapsed / len(sends) * 1000:.0f} ms each). Answers: "
          + ", ".join(f"{n} x HTTP {code}" for code, n in sorted(answers.items())))
    if first_refusal:
        print(f"First refusal: {first_refusal}")
    print("Now watch the queue: python -m app.jobs status")


if __name__ == "__main__":
    main()
