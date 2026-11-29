"""SARIF 2.1.0 output, so FlagCov findings show up in GitHub's Security tab (code scanning).

Each finding is anchored at the line of code that reads the flag (from ``--scan``). Findings
for flags no scanned code reads (stale flags) have no code location and are skipped, because
code scanning needs one.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from flagcov import __version__
from flagcov.analyze import Report, _pct

RULES = {
    "untested-variant": ("Untested flag variant", "A variant production serves to real traffic has never been run by a test."),
    "untested-segment": ("Untested segment override", "Users in this segment get a value no test has run."),
    "untested-identity": ("Untested identity override", "An identity override serves a value no test has run."),
    "untested-default": ("Flag never read by tests", "Production serves this flag, but no test ever evaluated it."),
    "untested-kill-switch": ("Kill switch never tested", "Turning this flag off during an incident runs a code path no test has executed."),
    "experiment-not-ready": ("Experiment not ready to ramp", "An arm of this A/B test receives traffic but has never been run by a test."),
    "unknown-flag": ("Flag missing from Flagsmith", "Code reads a flag that does not exist in the environment, so it always gets the code default."),
}


def _git_root() -> Path | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip()
        return Path(out)
    except (OSError, subprocess.CalledProcessError):
        return None


def _location(ref: str, root: Path | None) -> dict[str, Any]:
    file, _, line = ref.rpartition(":")
    path = Path(file)
    uri = path.as_posix()
    if root is not None:
        try:
            uri = Path(os.path.relpath(path.resolve(), root.resolve())).as_posix()
        except ValueError:  # different drive on Windows
            pass
    return {"physicalLocation": {"artifactLocation": {"uri": uri, "uriBaseId": "%SRCROOT%"}, "region": {"startLine": max(1, int(line or 1))}}}


def sarif(report: Report) -> dict[str, Any]:
    root = _git_root()
    results: list[dict[str, Any]] = []

    def add(rule: str, level: str, flag: str, message: str, refs: list[str] | None = None) -> None:
        refs = refs if refs is not None else report.references.get(flag, [])
        if not refs:
            return
        results.append({
            "ruleId": f"flagcov/{rule}",
            "level": level,
            "message": {"text": message},
            "locations": [_location(refs[0], root)],
            "relatedLocations": [{"id": i, **_location(r, root)} for i, r in enumerate(refs[1:5], start=1)],
            "partialFingerprints": {"flagcovFinding": f"{rule}:{flag}:{message.split(':')[0]}"},
            "properties": {"flag": flag},
        })

    for f in report.live_flags:
        for s in f.states:
            if s.covered:
                continue
            if s.kind == "kill_switch":
                add("untested-kill-switch", "note", f.flag, f"`{f.flag}`: the off (kill switch) path has never been run by a test.")
            elif s.kind == "variant" or (s.kind == "default" and f.evaluated):
                weight = s.weight or 0
                add("untested-variant", "error" if weight >= 25 else "warning", f.flag,
                    f"`{f.flag}` = `{s.label}`: {_pct(weight)} of production traffic runs code no test has executed.")
            elif s.kind == "default":
                add("untested-default", "error", f.flag, f"`{f.flag}`: production serves it to 100% of traffic, but no test ever reads it.")
            elif s.kind == "segment":
                add("untested-segment", "warning", f.flag, f"`{f.flag}` = `{s.label}` for segment \"{s.segment}\" ({s.rule}): never run by a test.")
            elif s.kind == "identity":
                add("untested-identity", "note", f.flag, f"`{f.flag}` = `{s.label}` for identity \"{s.identifier}\": never run by a test.")

    from flagcov.experiments import experiments

    for e in experiments(report):
        if not e.ready:
            arms = ", ".join(f"{a.label} {_pct(a.weight)}" for a in e.arms if not a.covered and a.weight > 0)
            add("experiment-not-ready", "error", e.flag, f"Experiment `{e.flag}` is not ready to ramp: untested arms {arms}.")

    for key, refs in report.unknown_flags.items():
        add("unknown-flag", "warning", key, f"`{key}` is read in code but does not exist in Flagsmith, so it always returns the default.", refs)

    used = sorted({r["ruleId"].split("/", 1)[1] for r in results})
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "FlagCov",
                "version": __version__,
                "informationUri": "https://github.com/AryanMashalkar/flagcov",
                "rules": [
                    {"id": f"flagcov/{rid}", "name": RULES[rid][0].title().replace(" ", ""), "shortDescription": {"text": RULES[rid][0]},
                     "fullDescription": {"text": RULES[rid][1]}, "helpUri": "https://github.com/AryanMashalkar/flagcov#built-for-experimentation"}
                    for rid in used
                ],
            }},
            "automationDetails": {"id": f"flagcov/{report.environment or 'environment'}"},
            "results": results,
        }],
    }
