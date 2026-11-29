import copy
import hashlib
import hmac
import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from flagcov.recorder import Record
from flagcov.watch import Guard, assess, make_server

RECORDS = [Record("checkout_flow", a, "string") for a in ("classic", "one_page")]


def ramp_express(doc, weight):
    fs = next(f for f in doc["feature_states"] if f["feature"]["name"] == "checkout_flow")
    for v in fs["multivariate_feature_state_values"]:
        if v["multivariate_feature_option"]["value"] == "express":
            v["percentage_allocation"] = weight


@pytest.fixture
def live(doc):
    """A 'Flagsmith' whose document we can change, like someone editing the dashboard."""
    state = {"doc": copy.deepcopy(doc)}
    return state


@pytest.fixture
def slack():
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/hook", got
    srv.shutdown()


def test_ramp_in_dashboard_raises_alert(live, slack, tmp_path):
    url, got = slack
    lines = []
    g = Guard(lambda: copy.deepcopy(live["doc"]), RECORDS, notify_url=url, log_path=tmp_path / "alerts.jsonl", out=lines.append)
    g.start()
    assert "watching 1 experiment" in lines[0]
    assert g.check("poll")["changes"] == []  # nothing changed yet: no alert
    assert not (tmp_path / "alerts.jsonl").exists()

    ramp_express(live["doc"], 50)  # someone ramps express 10% -> 50% in the dashboard
    r = g.check("webhook:FLAG_UPDATED")
    assert r["alert"] is True
    assert {"flag": "checkout_flow", "arm": "express", "before": 10, "after": 50, "tested": False} in r["changes"]
    assert "NOT SAFE, 50% of traffic runs untested code" in r["text"]
    logged = [json.loads(x) for x in (tmp_path / "alerts.jsonl").read_text().splitlines()]
    assert logged[-1]["trigger"] == "webhook:FLAG_UPDATED"
    assert got and got[-1]["text"].startswith("🚨 FlagCov ALERT") and "express: 10% -> 50%" in got[-1]["text"]


def test_change_to_tested_arms_is_not_an_alert(doc):
    records = [Record("checkout_flow", a, "string") for a in ("classic", "one_page", "express")]
    before = {"checkout_flow": {"classic": 60, "one_page": 30, "express": 10}}
    ramp_express(doc, 50)
    from flagcov.analyze import analyze

    r = assess(analyze(doc, records), before)
    assert r["changes"] and r["alert"] is False and r["unsafe"] == []
    assert "express: 10% -> 50%" in r["text"] and "NEVER TESTED" not in r["text"]


def test_webhook_server_with_signature(live, tmp_path):
    g = Guard(lambda: copy.deepcopy(live["doc"]), RECORDS, log_path=tmp_path / "a.jsonl", out=lambda s: None)
    g.start()
    srv = make_server(g, "127.0.0.1", 0, secret="s3cret")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    body = json.dumps({"event_type": "FLAG_UPDATED", "data": {}}).encode()

    bad = urllib.request.Request(base + "/flagsmith-webhook", data=body, headers={"X-Flagsmith-Signature": "nope"}, method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(bad)
    assert exc.value.code == 401

    ramp_express(live["doc"], 40)
    sig = hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    ok = urllib.request.Request(base + "/flagsmith-webhook", data=body, headers={"X-Flagsmith-Signature": sig}, method="POST")
    assert urllib.request.urlopen(ok).status == 202
    for _ in range(50):
        if (tmp_path / "a.jsonl").exists():
            break
        time.sleep(0.1)
    status = json.loads(urllib.request.urlopen(base + "/status").read())
    assert status["trigger"] == "webhook:FLAG_UPDATED" and status["alert"] is True
    srv.shutdown()
