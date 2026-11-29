import json

import pytest

from flagcov import report as render
from flagcov.analyze import analyze
from flagcov.cli import main
from flagcov.environment import EnvironmentError_
from flagcov.html import dashboard
from flagcov.policy import check, load
from flagcov.policy import terminal as policy_terminal
from flagcov.recorder import Record
from flagcov.sarif import sarif

REFS = {"checkout_flow": ["shop.py:18"], "dark_mode": ["shop.py:42"], "new_search": ["shop.py:43"],
        "free_shipping_threshold": ["shop.py:19"], "recommendation_v2": ["shop.py:44"]}


def rec(*arms):
    return [Record("checkout_flow", a, "string") for a in arms] + [
        Record("dark_mode", True, "boolean"), Record("new_search", False, "boolean"), Record("free_shipping_threshold", 499, "integer")]


@pytest.fixture
def report(doc):
    return analyze(doc, rec("classic", "one_page"), REFS)


# ------------------------------------------------------------------ SARIF

def test_sarif_is_valid_and_anchored_at_code(report):
    s = sarif(report)
    assert s["version"] == "2.1.0"
    run = s["runs"][0]
    rules = {r["id"] for r in run["tool"]["driver"]["rules"]}
    ids = [r["ruleId"] for r in run["results"]]
    assert set(ids) <= rules
    assert "flagcov/experiment-not-ready" in ids and "flagcov/unknown-flag" in ids
    express = next(r for r in run["results"] if r["ruleId"] == "flagcov/untested-variant")
    assert "express" in express["message"]["text"] and "10%" in express["message"]["text"]
    loc = express["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"].endswith("shop.py") and loc["region"]["startLine"] == 18
    assert all(r["locations"] for r in run["results"])  # code scanning needs a location
    assert len({r["partialFingerprints"]["flagcovFinding"] for r in run["results"]}) == len(run["results"])


def test_sarif_skips_findings_without_code_location(doc):
    s = sarif(analyze(doc, rec("classic")))  # no --scan: no locations
    assert s["runs"][0]["results"] == []


# ------------------------------------------------------------------ policy

def write_policy(tmp_path, text):
    p = tmp_path / ".flagcov.toml"
    p.write_text(text)
    return p


def test_policy_rules(tmp_path, report):
    p = write_policy(tmp_path, """
[policy]
max_untested_traffic = 5
experiments_must_be_ready = true
require_kill_switch_tests = ["checkout_flow"]
fail_on_unknown_flags = true
fail_on_stale_flags = true
[policy.flags.checkout_flow]
max_untested_traffic = 20
""")
    rules = sorted(v.rule for v in check(report, load(p)))
    # checkout_flow is 10% untested but its own limit is 20%, so max_untested_traffic passes
    assert rules == ["experiments_must_be_ready", "fail_on_stale_flags", "fail_on_unknown_flags", "require_kill_switch_tests"]
    assert "4 rule(s) broken" in policy_terminal(check(report, load(p)))


def test_policy_passes_when_everything_tested(tmp_path, doc):
    records = rec("classic", "one_page", "express") + [Record("legacy_promo_banner", True, "boolean")]
    p = write_policy(tmp_path, "[policy]\nmax_untested_traffic = 0\nexperiments_must_be_ready = true\n")
    assert check(analyze(doc, records), load(p)) == []
    assert policy_terminal([]) == "Policy: all rules pass."


def test_policy_rejects_typos(tmp_path):
    p = write_policy(tmp_path, "[policy]\nmax_untested_trafic = 5\n")
    with pytest.raises(EnvironmentError_, match="max_untested_trafic"):
        load(p)
    with pytest.raises(EnvironmentError_, match="not found"):
        load(tmp_path / "nope.toml")


def test_cli_policy_fails_the_run(tmp_path, demo_env_path, monkeypatch, capsys):
    write_policy(tmp_path, "[policy]\nexperiments_must_be_ready = true\n")
    monkeypatch.chdir(tmp_path)  # .flagcov.toml is picked up from the current directory
    code = main(["report", "--env", str(demo_env_path), "--evaluations", "none.json", "--format", "md"])
    out = capsys.readouterr()
    assert code == 2 and "Policy" in out.out and "experiments_must_be_ready" in out.err


# ------------------------------------------------------------------ HTML

def test_dashboard_is_self_contained(report, tmp_path):
    from flagcov.policy import Violation

    html = dashboard(report, history=[{"commit": "a1", "state_coverage": 50, "untested_traffic": 40},
                                      {"commit": "b2", "state_coverage": 71, "untested_traffic": 10}],
                     violations=[Violation("experiments_must_be_ready", "checkout_flow", "Experiment `checkout_flow` has untested arms")])
    assert html.startswith("<!doctype html>") and "</html>" in html
    assert "<script" not in html and "http://" not in html.replace("http://www.w3.org", "")  # no external assets
    assert "NOT READY" in html and "0/1" in html and "<polyline" in html and "1 RULE(S) BROKEN" in html


def test_dashboard_escapes_flag_names(doc):
    doc["feature_states"][0]["feature"]["name"] = "<img src=x onerror=alert(1)>"
    html = dashboard(analyze(doc, []))
    assert "<img src=x" not in html and "&lt;img src=x" in html


def test_write_all_includes_html_and_sarif(report, tmp_path):
    files = render.write_all(report, tmp_path)
    assert files["html"].read_text(encoding="utf-8").startswith("<!doctype html>")
    assert json.loads(files["sarif"].read_text(encoding="utf-8"))["version"] == "2.1.0"


def test_cli_survives_a_legacy_console_encoding(demo_env_path, monkeypatch):
    import io
    import sys

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252")  # e.g. a Windows terminal
    monkeypatch.setattr(sys, "stdout", console)
    assert main(["report", "--env", str(demo_env_path), "--evaluations", "none.json", "--format", "html"]) == 0
    console.flush()
    assert "🚩".encode() in raw.getvalue()
