"""Flag coverage over time: compare with a baseline report and keep a history file.

* ``compare(current, baseline)`` -> what changed since the base branch (for PR comments).
* ``append(report, path)`` -> one JSON line per run (commit, coverage, untested traffic, per flag).
* ``trend(path)`` -> a small text/markdown view of the last runs.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from flagcov.analyze import Report

BARS = " .:-=+*#%@"


def summary(report: Report) -> dict[str, Any]:
    return {
        "state_coverage": round(report.state_coverage, 2),
        "untested_traffic": round(report.untested_traffic, 2),
        "flags": {f.flag: round(f.untested_traffic, 2) for f in report.live_flags},
        "splits": _splits(report),
    }


def _splits(report: Report) -> dict[str, dict[str, float]]:
    from flagcov.experiments import splits

    return splits(report)


def _splits_from_report_json(data: dict[str, Any]) -> dict[str, dict[str, float]]:
    out = {}
    for f in data["flags"]:
        if f.get("stale") or not any(s.get("kind") == "variant" for s in f.get("states", [])):
            continue
        out[f["flag"]] = {s["label"]: float(s["weight"] or 0) for s in f["states"] if s.get("kind") in ("default", "variant") and s.get("weight") is not None}
    return out


def load_baseline(path: str | Path) -> dict[str, Any] | None:
    p = Path(path)
    if not p.is_file():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    if "flags" in data and isinstance(data["flags"], list):  # a full report.json
        return {
            "state_coverage": data.get("state_coverage", 0),
            "untested_traffic": data.get("untested_traffic", 0),
            # Stale flags aren't live; older report.json files only list them under unreferenced_flags.
            "flags": {
                f["flag"]: f.get("untested_traffic", 0)
                for f in data["flags"]
                if not f.get("stale", f["flag"] in (data.get("unreferenced_flags") or []) and not f.get("evaluated"))
            },
            "splits": _splits_from_report_json(data),
        }
    return data


def compare(report: Report, baseline: dict[str, Any]) -> dict[str, Any]:
    from flagcov.experiments import split_changes

    now = summary(report)
    flags = []
    for name in sorted(set(now["flags"]) | set(baseline.get("flags", {}))):
        before = baseline.get("flags", {}).get(name)
        after = now["flags"].get(name)
        if before != after:
            flags.append({"flag": name, "before": before, "after": after})
    return {
        "state_coverage": (baseline.get("state_coverage", 0), now["state_coverage"]),
        "untested_traffic": (baseline.get("untested_traffic", 0), now["untested_traffic"]),
        "flags": flags,
        "splits": split_changes(report, baseline.get("splits") or {}),
    }


def _commit() -> str:
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha[:7]
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "local"


def append(report: Report, path: str | Path) -> dict[str, Any]:
    entry = {"when": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "commit": _commit(), **summary(report)}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return entry


def read(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def sparkline(values: list[float], lo: float = 0, hi: float = 100) -> str:
    if not values:
        return ""
    span = (hi - lo) or 1
    return "".join(BARS[min(len(BARS) - 1, max(0, int((v - lo) / span * (len(BARS) - 1))))] for v in values)


def trend(path: str | Path, last: int = 20) -> str:
    rows = read(path)[-last:]
    if not rows:
        return "No history yet."
    cov = [r["state_coverage"] for r in rows]
    lines = [
        f"state coverage  [{sparkline(cov)}]  {cov[0]:.0f}% -> {cov[-1]:.0f}%  ({len(rows)} runs)",
        f"untested traffic (worst flag)  {rows[0]['untested_traffic']:.0f}% -> {rows[-1]['untested_traffic']:.0f}%",
        "",
        "commit   when                  coverage  untested",
    ]
    lines += [f"{r['commit']:<8} {r['when']:<21} {r['state_coverage']:>7.0f}%  {r['untested_traffic']:>7.0f}%" for r in rows]
    return "\n".join(lines)


def markdown_delta(delta: dict[str, Any]) -> str:
    (c0, c1), (u0, u1) = delta["state_coverage"], delta["untested_traffic"]

    def arrow(a: float, b: float, good_up: bool) -> str:
        if abs(a - b) < 0.05:
            return "no change"
        better = (b > a) == good_up
        return ("🟢 " if better else "🔴 ") + f"{a:.0f}% → {b:.0f}%"

    out = [f"**Compared with the base branch:** flag states tested {arrow(c0, c1, True)} · untested traffic (worst flag) {arrow(u0, u1, False)}"]
    if delta["flags"]:
        changes = []
        for f in delta["flags"]:
            b, a = f["before"], f["after"]
            if b is None:
                changes.append(f"`{f['flag']}` new ({a:.0f}% untested)")
            elif a is None:
                changes.append(f"`{f['flag']}` gone")
            else:
                changes.append(f"`{f['flag']}` {b:.0f}% → {a:.0f}% untested")
        out.append("Changed flags: " + ", ".join(changes))
    if delta.get("splits"):
        from flagcov.experiments import markdown_split_changes

        out.append(markdown_split_changes(delta["splits"]).rstrip())
    return "\n".join(out) + "\n"
