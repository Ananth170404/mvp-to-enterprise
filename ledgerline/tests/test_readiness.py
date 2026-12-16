"""scripts/readiness.py (Chapter 15): finds evidence, sorts by product type."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "readiness.py"


def run(path, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--path", str(path), *args],
                          capture_output=True, text=True, encoding="utf-8")


def test_an_empty_repository_has_everything_to_do(tmp_path):
    out = run(tmp_path, "--type", "saas").stdout
    assert "NOW  0 of" in out
    assert "Next: Automated tests (ch 1)" in out


def test_evidence_is_found_and_markdown_is_not_evidence(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_x(): pass\n")
    (tmp_path / "app.py").write_text('@app.get("/healthz")\ndef h(): ...\n')
    (tmp_path / "NOTES.md").write_text("We use gitleaks and sentry_sdk.\n")   # prose, not practice
    out = run(tmp_path, "--type", "saas").stdout
    assert "✓ Automated tests" in out
    assert "app.py:1" in out
    assert "✗ Error tracking" in out


def test_types_combine_to_the_most_urgent(tmp_path):
    saas = run(tmp_path, "--type", "saas").stdout
    both = run(tmp_path, "--type", "saas,ai").stdout
    assert "Evals gate" not in saas            # not needed without AI
    assert "✗ Evals gate" in both.split("SOON")[0]  # now, with it


def test_unknown_type_is_refused(tmp_path):
    r = run(tmp_path, "--type", "spaceship")
    assert r.returncode == 2 and "Unknown type" in r.stderr
