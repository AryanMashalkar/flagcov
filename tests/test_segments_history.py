import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from flagcov import report as render
from flagcov.analyze import analyze
from flagcov.cli import main
from flagcov.environment import EnvironmentError_
from flagcov.history import append, compare, load_baseline, markdown_delta, read, sparkline, trend
from flagcov.recorder import Record, Recorder
from flagcov.segments import admin_auth, fetch_identities, load_shares, segment_names, shares_from_identities

pytest.importorskip("flag_engine")

IDENTITIES = [{"identifier": f"u{i}", "traits": {"plan": "enterprise" if i < 2 else "free"}} for i in range(50)]


def demo_records():
    return [
        Record("checkout_flow", "classic", "string"),
        Record("checkout_flow", "one_page", "string"),
        Record("dark_mode", True, "boolean"),
        Record("new_search", False, "boolean"),
        Record("free_shipping_threshold", 499, "integer"),
        Record("legacy_promo_banner", True, "boolean"),
    ]


# ------------------------------------------------------------------ segment sizes

def test_shares_from_identities_uses_flagsmith_engine(doc):
    result = shares_from_identities(doc, IDENTITIES)
    assert segment_names(doc) == ["enterprise"]
    assert result == {"source": "identities", "identities": 50, "segments": {"enterprise": 4.0}}


def test_no_identities_gives_zero(doc):
    assert shares_from_identities(doc, [])["segments"] == {"enterprise": 0.0}


def test_load_shares_both_formats(tmp_path):
    a = tmp_path / "a.json"
    a.write_text(json.dumps({"source": "identities", "identities": 50, "segments": {"enterprise": 4.0}}))
    b = tmp_path / "b.json"
    b.write_text(json.dumps({"enterprise": 12, "note": "hand-written"}))
    assert load_shares(a) == {"enterprise": 4.0}
    assert load_shares(b) == {"enterprise": 12.0}


def test_segment_share_changes_untested_traffic(doc):
    plain = analyze(doc, demo_records())
    checkout = next(f for f in plain.flags if f.flag == "checkout_flow")
    assert checkout.untested_traffic == 10  # express only; the segment has no size yet

    sized = analyze(doc, demo_records(), segment_shares={"enterprise": 4.0})
    checkout = next(f for f in sized.flags if f.flag == "checkout_flow")
    seg = next(s for s in checkout.states if s.kind == "segment")
    assert seg.share == 4.0
    assert seg.where == 'segment "enterprise" (plan == enterprise), 4% of identities'
    # 96% of users get the 60/30/10 split (express untested: 9.6) + 4% get untested invoice = 13.6
    assert checkout.untested_traffic == pytest.approx(13.6)


def test_segment_share_when_segment_is_tested(doc):
    records = demo_records() + [Record("checkout_flow", "invoice", "string", targeting_key="c", traits={"plan": "enterprise"})]
    checkout = next(f for f in analyze(doc, records, segment_shares={"enterprise": 4.0}).flags if f.flag == "checkout_flow")
    assert checkout.untested_traffic == pytest.approx(9.6)


def test_report_shows_segment_size(doc):
    text = render.terminal(analyze(doc, demo_records(), segment_shares={"enterprise": 4.0}))
    assert "4% of identities" in text and text.isascii()


@pytest.fixture
def admin_api():
    """Fake self-hosted Flagsmith Admin API: paginated identities + per-identity traits."""
    seen = {"auth": set()}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen["auth"].add(self.headers.get("Authorization"))
            if self.headers.get("Authorization") not in ("Api-Key good", "Token good"):
                self.send_response(401)
                self.end_headers()
                return
            base = "/api/v1/environments/envkey/identities/"
            if self.path.startswith(base + "?"):
                page = 2 if "page=2" in self.path else 1
                ids = list(range(0, 30)) if page == 1 else list(range(30, 50))
                nxt = f"http://127.0.0.1:{self.server.server_port}{base}?page_size=100&page=2" if page == 1 else None
                body = {"results": [{"id": i, "identifier": f"u{i}"} for i in ids], "next": nxt}
            elif self.path.startswith(base) and self.path.endswith("/traits/"):
                i = int(self.path[len(base):].split("/")[0])
                # The shape self-hosted Flagsmith really returns: paginated, typed value columns.
                body = {"count": 1, "next": None, "results": [{"id": i, "trait_key": "plan", "value_type": "unicode", "integer_value": None,
                        "string_value": "enterprise" if i < 2 else "free", "boolean_value": None, "float_value": None}]}
            else:
                self.send_response(404)
                self.end_headers()
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/api/v1/", seen
    server.shutdown()


def test_fetch_identities_paginates(admin_api):
    url, seen = admin_api
    idents = fetch_identities(url, "envkey", "Api-Key good")
    assert len(idents) == 50 and idents[0] == {"identifier": "u0", "traits": {"plan": "enterprise"}}
    assert len(fetch_identities(url, "envkey", "Token good", limit=7)) == 7


def test_fetch_identities_bad_auth(admin_api):
    url, _ = admin_api
    with pytest.raises(EnvironmentError_, match="HTTP 401"):
        fetch_identities(url, "envkey", "Api-Key bad")


def test_trait_value_shapes():
    from flagcov.segments import _trait_value

    assert _trait_value({"trait_key": "a", "trait_value": 3}) == 3
    assert _trait_value({"value_type": "int", "integer_value": 7, "string_value": None}) == 7
    assert _trait_value({"value_type": "bool", "boolean_value": False}) is False
    assert _trait_value({"float_value": 1.5}) == 1.5


def test_admin_auth():
    assert admin_auth(api_key="k") == "Api-Key k"
    assert admin_auth(token="t") == "Token t"
    with pytest.raises(EnvironmentError_):
        admin_auth()


def test_cli_segments(admin_api, demo_env_path, tmp_path, capsys):
    url, _ = admin_api
    out = tmp_path / "shares.json"
    assert main(["segments", "--env", str(demo_env_path), "--api-url", url, "--environment", "envkey", "--admin-api-key", "good", "-o", str(out)]) == 0
    assert "50 identities -> enterprise: 4.0%" in capsys.readouterr().out
    assert load_shares(out) == {"enterprise": 4.0}


# ------------------------------------------------------------------ history & baseline

def test_compare_and_markdown_delta(doc):
    before = analyze(doc, demo_records())
    after = analyze(doc, demo_records() + [Record("checkout_flow", "express", "string")])
    base = {"state_coverage": before.state_coverage, "untested_traffic": before.untested_traffic, "flags": {f.flag: f.untested_traffic for f in before.live_flags}}
    delta = compare(after, base)
    assert delta["untested_traffic"] == (10, 0)
    assert {"flag": "checkout_flow", "before": 10, "after": 0} in delta["flags"]
    md = markdown_delta(delta)
    assert "🟢" in md and "`checkout_flow` 10% → 0% untested" in md


def test_load_baseline_from_report_json(tmp_path, doc):
    files = render.write_all(analyze(doc, demo_records()), tmp_path)
    base = load_baseline(files["json"])
    assert base["untested_traffic"] == 10 and base["flags"]["checkout_flow"] == 10
    assert load_baseline(tmp_path / "missing.json") is None


def test_markdown_includes_delta(doc):
    report = analyze(doc, demo_records())
    md = render.markdown(report, delta=compare(report, {"state_coverage": 50, "untested_traffic": 40, "flags": {"checkout_flow": 40}}))
    assert "Compared with the base branch" in md and "40% → 10%" in md


def test_history_append_and_trend(tmp_path, doc, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", "abcdef123456")
    path = tmp_path / "h" / "history.jsonl"
    append(analyze(doc, demo_records()), path)
    append(analyze(doc, demo_records() + [Record("checkout_flow", "express", "string")]), path)
    rows = read(path)
    assert [r["commit"] for r in rows] == ["abcdef1", "abcdef1"]
    out = trend(path)
    assert "2 runs" in out and "10% -> 0%" in out
    assert trend(tmp_path / "none.jsonl") == "No history yet."


def test_sparkline():
    assert sparkline([0, 50, 100]) == " =@"
    assert sparkline([]) == ""


def test_cli_report_baseline_history_and_dirs(tmp_path, demo_env_path, capsys):
    js = tmp_path / "evals" / "js"
    js.mkdir(parents=True)
    py = tmp_path / "evals" / "evaluations.json"
    r1 = Recorder()
    r1.add(Record("checkout_flow", "classic", "string"))
    r1.dump(py)
    r2 = Recorder()
    r2.add(Record("checkout_flow", "express", "string", source="openfeature-js"))
    r2.dump(js / "evaluations-js-1.json")
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"state_coverage": 10, "untested_traffic": 100, "flags": {"checkout_flow": 40}}))
    hist = tmp_path / "history.jsonl"
    code = main(["report", "--env", str(demo_env_path), "--evaluations", str(tmp_path / "evals"), "--baseline", str(base), "--history", str(hist), "--format", "md"])
    assert code == 0
    md = capsys.readouterr().out
    assert "Compared with the base branch" in md
    assert len(read(hist)) == 1
    assert main(["history", str(hist)]) == 0
    assert "1 runs" in capsys.readouterr().out


def test_load_many_ignores_unknown_fields(tmp_path):
    f = tmp_path / "evaluations-js-9.json"
    f.write_text(json.dumps([{"flag": "x", "value": 1, "value_type": "number", "extra": "ignored"}]))
    assert Recorder.load_many([tmp_path])[0].flag == "x"
    assert Recorder.load_many([tmp_path / "nope"]) == []


def test_baseline_ignores_stale_flags(tmp_path, doc):
    referenced = {k: ["shop.py:1"] for k in ("checkout_flow", "dark_mode", "new_search", "free_shipping_threshold")}
    records = [r for r in demo_records() if r.flag != "legacy_promo_banner"]
    report = analyze(doc, records, referenced)
    files = render.write_all(report, tmp_path)
    base = load_baseline(files["json"])
    assert "legacy_promo_banner" not in base["flags"]  # stale: no code reads it
    assert compare(report, base)["flags"] == []  # same run, nothing changed
    old = json.loads(files["json"].read_text())  # report.json written before "stale" was added
    for f in old["flags"]:
        f.pop("stale")
    files["json"].write_text(json.dumps(old))
    assert "legacy_promo_banner" not in load_baseline(files["json"])["flags"]
