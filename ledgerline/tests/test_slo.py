"""SLO definitions, the reports built from them, and load-test settings (Chapter 11)."""

import json
import subprocess
import sys

import pytest

from app import config, security, slo


def test_every_slo_has_a_good_and_total_query_for_any_window():
    for s in slo.SLOS:
        expr = s.burn_rate("1h")
        assert "[1h]" in expr and "$w" not in expr
        assert 0.9 <= s.objective < 1
        assert expr.endswith(f"/ {1 - s.objective:.6g})")


def test_thresholds_are_histogram_bucket_edges():
    # An SLO can only count "under N seconds" if N is a bucket edge.
    from app.observability import job_wait  # noqa: F401  (the histogram exists)
    assert 'le=~"60|60\\\\.0"' in slo.by_name("job_wait").good
    assert 'le=~"1|1\\\\.0"' in slo.by_name("upload_latency").good


def test_alerts_pair_a_long_and_a_short_window():
    for severity, long_w, short_w, rate, _ in slo.ALERTS:
        assert severity in {"page", "ticket"} and rate >= 1
        assert long_w != short_w


def test_grafana_setup_builds_one_rule_per_slo_and_alert(tmp_path):
    out = subprocess.run([sys.executable, "-m", "scripts.setup_grafana", "--dry-run"],
                         capture_output=True, text=True, check=True)
    made = json.loads(out.stdout)
    assert len(made["rules"]) == len(slo.SLOS) * len(slo.ALERTS)
    uids = [r["uid"] for r in made["rules"]]
    assert len(set(uids)) == len(uids) and all(len(u) <= 40 for u in uids)
    assert all(r["noDataState"] == "OK" for r in made["rules"])


def test_rate_limit_overrides(monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(security, "settings", replace(security.settings, rate_limits="upload=100000/3600"))
    assert security.limits()["upload"] == (100000, 3600)
    assert security.limits()["signin"] == security.LIMITS["signin"]
    monkeypatch.setattr(security, "settings", replace(security.settings, rate_limits="uploads=5/60"))
    with pytest.raises(RuntimeError, match="Bad RATE_LIMITS"):
        security.limits()


def test_rate_limit_overrides_are_refused_in_production():
    from dataclasses import replace
    prod = replace(config.settings, app_env="production", dev_login=False, llm_provider="gemini",
                   llm_faults="", rate_limits="upload=100000/3600")
    with pytest.raises(RuntimeError, match="RATE_LIMITS"):
        config.validate(prod)
