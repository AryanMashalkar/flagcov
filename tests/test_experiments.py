import json

import pytest

from flagcov import experiments as ex
from flagcov import report as render
from flagcov.analyze import analyze
from flagcov.cli import main
from flagcov.history import compare, load_baseline
from flagcov.recorder import Record


def records(*arms):
    return [Record("checkout_flow", a, "string") for a in arms] + [Record("dark_mode", True, "boolean")]


def test_multivariate_flags_are_experiments(doc):
    (exp,) = ex.experiments(analyze(doc, records("classic", "one_page")))
    assert exp.flag == "checkout_flow"
    assert [(a.label, a.weight, a.covered, a.control) for a in exp.arms] == [
        ("classic", 60, True, True), ("one_page", 30, True, False), ("express", 10, False, False)]
    assert not exp.ready and exp.untested_traffic == 10 and exp.verdict == "NOT READY"
    assert ex.experiments(analyze(doc, records("classic", "one_page", "express")))[0].ready


def test_ramp_moves_traffic_from_control(doc):
    exp = ex.find(analyze(doc, records("classic", "one_page")), "checkout_flow")
    r = ex.ramp(exp, "express", 50)
    assert r["weights_after"] == {"classic": 20, "one_page": 30, "express": 50}
    assert (r["untested_before"], r["untested_after"], r["safe"], r["arm_tested"]) == (10, 50, False, False)
    safe = ex.ramp(ex.find(analyze(doc, records("classic", "one_page", "express")), "checkout_flow"), "express", 50)
    assert safe["safe"] and "SAFE" in ex.ramp_text(safe)


def test_ramp_limits(doc):
    exp = ex.find(analyze(doc, records("classic")), "checkout_flow")
    with pytest.raises(ValueError, match="up to 70%"):
        ex.ramp(exp, "express", 80)
    with pytest.raises(ValueError, match="control arm"):
        ex.ramp(exp, "classic", 50)
    with pytest.raises(KeyError, match="no arm"):
        ex.ramp(exp, "turbo", 5)
    with pytest.raises(KeyError, match="not a multivariate flag"):
        ex.find(analyze(doc, records("classic")), "dark_mode")


def test_split_change_in_dashboard_shows_in_pr_comment(doc, tmp_path):
    report = analyze(doc, records("classic", "one_page"))
    base_file = render.write_all(report, tmp_path)["json"]
    base = load_baseline(base_file)
    assert base["splits"] == {"checkout_flow": {"classic": 60, "one_page": 30, "express": 10}}
    assert compare(report, base)["splits"] == []
    # Someone ramps express 10% -> 40% in the Flagsmith dashboard, no PR.
    fs = next(f for f in doc["feature_states"] if f["feature"]["name"] == "checkout_flow")
    for v in fs["multivariate_feature_state_values"]:
        if v["multivariate_feature_option"]["value"] == "express":
            v["percentage_allocation"] = 40
    delta = compare(analyze(doc, records("classic", "one_page")), base)
    assert {"flag": "checkout_flow", "arm": "express", "before": 10, "after": 40, "tested": False} in delta["splits"]
    assert {"flag": "checkout_flow", "arm": "classic", "before": 60, "after": 30, "tested": True} in delta["splits"]
    md = render.markdown(analyze(doc, records("classic", "one_page")), delta=delta)
    assert "Experiment split changed in Flagsmith" in md and "`express` 10% → 40% (**untested**)" in md


def test_readiness_in_reports(doc):
    report = analyze(doc, records("classic", "one_page"))
    md = render.markdown(report)
    assert "### 🧪 Experiment readiness" in md and "⛔ not ready: 10% of traffic untested" in md
    text = render.terminal(report)
    assert "checkout_flow: NOT READY" in text and text.isascii()
    assert "### 🧪" not in render.markdown(report, changed_flags={"dark_mode"})


def test_cli_experiments_and_ramp(tmp_path, demo_env_path, capsys):
    from flagcov.recorder import Recorder

    ev = tmp_path / "evaluations.json"
    r = Recorder()
    for rec in records("classic", "one_page"):
        r.add(rec)
    r.dump(ev)
    base = ["--env", str(demo_env_path), "--evaluations", str(ev)]
    assert main(["experiments", *base]) == 0
    assert main(["experiments", *base, "--fail-not-ready"]) == 2
    assert "NOT READY" in capsys.readouterr().out
    assert main(["ramp", "checkout_flow", "express", "50", *base]) == 2
    assert "NOT SAFE: 50% of traffic" in capsys.readouterr().out
    assert main(["ramp", "checkout_flow", "express", "50", *base, "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["untested_after"] == 50
    assert main(["ramp", "checkout_flow", "express", "95", *base]) == 1
