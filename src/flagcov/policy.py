"""Team rules for flags, in ``.flagcov.toml``. CI fails when a rule is broken.

    [policy]
    max_untested_traffic = 5          # no flag may send more than 5% of its traffic to untested code
    experiments_must_be_ready = true  # every arm of every A/B test with traffic must be tested
    require_kill_switch_tests = ["checkout_flow"]   # the "off" path of these flags must be tested
    fail_on_unknown_flags = true      # code reads a flag that doesn't exist in Flagsmith
    fail_on_stale_flags = false       # a flag in Flagsmith that no code reads

    [policy.flags.checkout_flow]      # stricter (or looser) per flag
    max_untested_traffic = 0
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flagcov.analyze import Report, _pct
from flagcov.environment import EnvironmentError_

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

KNOWN = {"max_untested_traffic", "experiments_must_be_ready", "require_kill_switch_tests", "fail_on_unknown_flags", "fail_on_stale_flags", "flags"}


@dataclass
class Violation:
    rule: str
    flag: str | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "flag": self.flag, "message": self.message}


def load(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise EnvironmentError_(f"Policy file not found: {p}")
    if tomllib is None:
        raise EnvironmentError_("Reading .flagcov.toml on Python 3.10 needs `pip install tomli`.")
    data = tomllib.loads(p.read_text(encoding="utf-8"))
    policy = data.get("policy", data)
    unknown = set(policy) - KNOWN
    if unknown:
        raise EnvironmentError_(f"Unknown policy keys in {p}: {', '.join(sorted(unknown))}")
    return policy


def check(report: Report, policy: dict[str, Any]) -> list[Violation]:
    out: list[Violation] = []
    per_flag: dict[str, dict[str, Any]] = policy.get("flags", {}) or {}
    for f in report.live_flags:
        limit = per_flag.get(f.flag, {}).get("max_untested_traffic", policy.get("max_untested_traffic"))
        if limit is not None and f.untested_traffic > float(limit):
            out.append(Violation("max_untested_traffic", f.flag,
                                 f"`{f.flag}` sends {_pct(f.untested_traffic)} of its traffic to untested code (limit {_pct(float(limit))})."))
    if policy.get("experiments_must_be_ready"):
        from flagcov.experiments import experiments

        for e in experiments(report):
            if not e.ready:
                arms = ", ".join(a.label for a in e.arms if not a.covered and a.weight > 0)
                out.append(Violation("experiments_must_be_ready", e.flag, f"Experiment `{e.flag}` has untested arms with traffic: {arms}."))
    must_kill = set(policy.get("require_kill_switch_tests") or [])
    must_kill |= {k for k, v in per_flag.items() if v.get("require_kill_switch_test")}
    for f in report.live_flags:
        if f.flag in must_kill and any(s.kind == "kill_switch" and not s.covered for s in f.states):
            out.append(Violation("require_kill_switch_tests", f.flag, f"`{f.flag}` must have a tested kill switch, but the off path never ran."))
    if policy.get("fail_on_unknown_flags"):
        for key in report.unknown_flags:
            out.append(Violation("fail_on_unknown_flags", key, f"`{key}` is read in code but missing from Flagsmith."))
    if policy.get("fail_on_stale_flags"):
        for f in report.flags:
            if f.stale:
                out.append(Violation("fail_on_stale_flags", f.flag, f"`{f.flag}` is in Flagsmith but no code reads it."))
    return out


def terminal(violations: list[Violation]) -> str:
    if not violations:
        return "Policy: all rules pass."
    return "\n".join([f"Policy: {len(violations)} rule(s) broken"] + [f"  [{v.rule}] {v.message.replace('`', '')}" for v in violations])


def markdown(violations: list[Violation]) -> str:
    if not violations:
        return "✅ **Policy** (`.flagcov.toml`): all rules pass.\n"
    rows = "\n".join(f"- **{v.rule}**: {v.message}" for v in violations)
    return f"🚫 **Policy** (`.flagcov.toml`): {len(violations)} rule(s) broken\n{rows}\n"
