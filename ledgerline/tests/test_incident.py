"""Chapter 14: the incident log."""

import pytest

from app import incident


def test_an_incident_log_from_start_to_resolve(tmp_path):
    path = incident.start("Extractions failing", 2, tmp_path)
    incident.note("Gemini 503 on both models", tmp_path)
    with pytest.raises(SystemExit, match="already open"):
        incident.start("Another", 3, tmp_path)
    _, duration = incident.resolve("Provider recovered", tmp_path)
    text = path.read_text()
    assert text.startswith("# Extractions failing") and "Severity 2" in text
    lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert len(lines) == 3 and "Gemini 503" in lines[1] and lines[2].endswith(f"(open {duration})")
    with pytest.raises(SystemExit, match="No open incident"):
        incident.note("too late", tmp_path)
