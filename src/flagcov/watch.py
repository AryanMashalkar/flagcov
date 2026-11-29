"""Real-time experiment guard: ``flagcov watch``.

Flags change in the Flagsmith dashboard without a pull request. ``flagcov watch`` closes that gap:

* Flagsmith calls it (environment webhook) on every flag change, or it polls the environment
  document every N seconds where webhooks aren't available.
* It re-fetches the live environment document and checks it against the evaluations your test
  suite recorded (the ``.flagcov`` folder from CI).
* If an experiment's split changed, or traffic now reaches an untested arm, it raises an alert:
  stdout, a JSON-lines log, and an optional Slack-compatible webhook (``{"text": ...}``).

    flagcov watch --api-url https://flagsmith.example.com/api/v1/ --key ser.xxx \\
                  --evaluations .flagcov --port 8787 --notify-url https://hooks.slack.com/...
    # then in Flagsmith: Environment settings -> Webhooks -> http://<host>:8787/flagsmith-webhook
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from flagcov.analyze import Report, _pct, analyze
from flagcov.experiments import experiments, split_changes, splits


def assess(report: Report, before: dict[str, dict[str, float]] | None) -> dict[str, Any]:
    """What changed since ``before``, and is every experiment still safe?"""
    changes = split_changes(report, before or {}) if before is not None else []
    exps = experiments(report)
    unsafe = [e for e in exps if not e.ready]
    lines = []
    for c in changes:
        lines.append(f"{c['flag']} / {c['arm']}: {_pct(c['before'])} -> {_pct(c['after'])}" + ("" if c["tested"] else " (arm NEVER TESTED)"))
    for e in unsafe:
        arms = ", ".join(f"{a.label} {_pct(a.weight)}" for a in e.arms if not a.covered and a.weight > 0)
        lines.append(f"{e.flag}: NOT SAFE, {_pct(e.untested_traffic)} of traffic runs untested code ({arms})")
    raised = any(not c["tested"] for c in changes) or (bool(changes) and bool(unsafe))
    return {
        "changes": changes,
        "unsafe": [e.to_dict() for e in unsafe],
        "alert": raised,
        "text": "\n".join(lines) if lines else "All experiments ready: every arm with traffic has been tested.",
    }


class Guard:
    def __init__(self, load_doc: Callable[[], dict[str, Any]], records: list, referenced: dict | None = None, shares: dict | None = None,
                 notify_url: str | None = None, log_path: str | Path | None = None, out: Callable[[str], None] = print) -> None:
        self.load_doc, self.records, self.referenced, self.shares = load_doc, records, referenced, shares
        self.notify_url, self.log_path, self.out = notify_url, Path(log_path) if log_path else None, out
        self.splits: dict[str, dict[str, float]] | None = None
        self.last: dict[str, Any] = {}
        self.lock = threading.Lock()

    def _report(self) -> Report:
        return analyze(self.load_doc(), self.records, self.referenced, self.shares)

    def start(self) -> dict[str, Any]:
        report = self._report()
        with self.lock:
            self.splits = splits(report)
            self.last = {**assess(report, None), "trigger": "start", "at": _now()}
        exps = ", ".join(f"{k} ({'/'.join(f'{a} {_pct(w)}' for a, w in v.items())})" for k, v in self.splits.items()) or "none"
        self.out(f"[flagcov watch] watching {len(self.splits)} experiment(s): {exps}")
        self.out(f"[flagcov watch] {self.last['text']}")
        return self.last

    def check(self, trigger: str, attempts: int = 1, wait: float = 1.0) -> dict[str, Any]:
        """Re-fetch and compare. Webhooks can arrive a moment before the document reflects the
        change, so a webhook-triggered check retries briefly until something differs."""
        with self.lock:
            for i in range(attempts):
                report = self._report()
                result = assess(report, self.splits)
                if result["changes"] or i == attempts - 1:
                    break
                time.sleep(wait)
            self.splits = splits(report)
            result = {**result, "trigger": trigger, "at": _now()}
            self.last = result
        if result["changes"] or result["alert"]:
            self._emit(result)
        return result

    def _emit(self, result: dict[str, Any]) -> None:
        head = "ALERT" if result["alert"] else "change"
        text = f"FlagCov {head} ({result['trigger']}): {result['text']}"
        for line in text.splitlines():
            self.out(f"[flagcov watch] {line}")
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(result, default=str) + "\n")
        if self.notify_url:
            body = json.dumps({"text": ("🚨 " if result["alert"] else "🧪 ") + text}).encode()
            req = urllib.request.Request(self.notify_url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                urllib.request.urlopen(req, timeout=10).read()
            except Exception as exc:  # noqa: BLE001 - a failed notification must not stop the guard
                self.out(f"[flagcov watch] could not notify {self.notify_url}: {exc}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_server(guard: Guard, host: str, port: int, secret: str | None = None) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") in ("/status", "/health", ""):
                self._send(200, guard.last)
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if secret:
                sent = self.headers.get("X-Flagsmith-Signature", "")
                want = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
                if not hmac.compare_digest(sent, want):
                    self._send(401, {"error": "bad signature"})
                    return
            try:
                event = json.loads(body or b"{}").get("event_type", "webhook")
            except ValueError:
                event = "webhook"
            self._send(202, {"accepted": True})
            threading.Thread(target=guard.check, args=(f"webhook:{event}", 6, 1.0), daemon=True).start()

        def log_message(self, *args: Any) -> None:
            pass

    return ThreadingHTTPServer((host, port), Handler)


def run(guard: Guard, host: str, port: int, poll: float | None, secret: str | None) -> int:  # pragma: no cover - loop
    guard.start()
    server = make_server(guard, host, port, secret)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    guard.out(f"[flagcov watch] listening for Flagsmith webhooks on http://{host}:{port}/flagsmith-webhook"
              + (f", polling every {poll:g}s" if poll else ""))
    sys.stdout.flush()
    try:
        while True:
            time.sleep(poll or 3600)
            if poll:
                guard.check("poll")
    except KeyboardInterrupt:
        server.shutdown()
    return 0
