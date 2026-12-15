"""A timestamped incident log, kept while it happens (guide Chapter 14).

    python -m app.incident start "Extractions failing" --sev 2
    python -m app.incident note "Gemini returns 503 on both models; breaker open"
    python -m app.incident note "Decided: wait it out, no retries raised"
    python -m app.incident resolve "Provider recovered; re-extracted 22 invoices"
    python -m app.incident show

Writes Markdown to data/incidents/ (mounted from your machine), one file per
incident, every line stamped in UTC. A timeline written afterwards from memory
is always tidier and less true; this is the raw one the postmortem starts from
(docs/incidents/template.md). Copy the file into docs/incidents/ with the
postmortem.
"""

import argparse
import re
from datetime import UTC, datetime
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "data" / "incidents"
CURRENT = ".current"


def _now() -> datetime:
    return datetime.now(UTC)


def _current(directory: Path) -> Path:
    pointer = directory / CURRENT
    if not pointer.exists():
        raise SystemExit("No open incident. Start one: python -m app.incident start \"what's wrong\" --sev 2")
    return directory / pointer.read_text().strip()


def _line(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(f"- {_now():%H:%M:%S}  {text}\n")


def start(title: str, sev: int, directory: Path = DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / CURRENT).exists():
        raise SystemExit(f"An incident is already open: {_current(directory).name}. Resolve it first.")
    when = _now()
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50]
    path = directory / f"{when:%Y-%m-%d-%H%M}-{slug}.md"
    path.write_text(f"# {title}\n\nSeverity {sev}. Started {when:%Y-%m-%d %H:%M:%S} UTC.\n\n"
                    f"## Timeline (UTC, {when:%Y-%m-%d})\n\n", encoding="utf-8")
    _line(path, f"Incident opened (Sev {sev}): {title}")
    (directory / CURRENT).write_text(path.name)
    return path


def note(text: str, directory: Path = DIR) -> Path:
    path = _current(directory)
    _line(path, text)
    return path


def resolve(text: str, directory: Path = DIR) -> tuple[Path, str]:
    path = _current(directory)
    started = re.search(r"Started (\S+ \S+) UTC", path.read_text(encoding="utf-8")).group(1)
    took = _now() - datetime.strptime(started, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    minutes = int(took.total_seconds() // 60)
    duration = f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
    _line(path, f"Resolved: {text} (open {duration})")
    with path.open("a", encoding="utf-8") as f:
        f.write("\n## Postmortem\n\nUse docs/incidents/template.md.\n")
    (directory / CURRENT).unlink()
    return path, duration


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("start")
    s.add_argument("title")
    s.add_argument("--sev", type=int, choices=[1, 2, 3, 4], required=True)
    sub.add_parser("note").add_argument("text")
    sub.add_parser("resolve").add_argument("text")
    sub.add_parser("show")
    args = parser.parse_args(argv)
    if args.command == "start":
        print(f"Opened {start(args.title, args.sev).name}")
    elif args.command == "note":
        note(args.text)
        print("noted")
    elif args.command == "resolve":
        path, duration = resolve(args.text)
        print(f"Resolved after {duration}: {path.name}")
    else:
        print(_current(DIR).read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
import os
