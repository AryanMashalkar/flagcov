"""Experiments: every Flagsmith multivariate flag is an A/B(/n) test.

Before you start or ramp one, every arm should have been run by a test. This module answers:

* readiness: is every arm of every experiment tested, and how much traffic hits the untested ones?
* ramp:      "if I move arm X to N%, how much traffic would hit untested code?"
* splits:    what each arm's weight is, so a split changed in the dashboard can be spotted in review.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from flagcov.analyze import FlagState, FlagSummary, Report, _pct


@dataclass
class Arm:
    label: str
    weight: float
    covered: bool
    hits: int
    control: bool

    def to_dict(self) -> dict[str, Any]:
        return {"arm": self.label, "weight": self.weight, "tested": self.covered, "hits": self.hits, "control": self.control}


@dataclass
class Experiment:
    flag: str
    arms: list[Arm]

    @property
    def untested_traffic(self) -> float:
        return sum(a.weight for a in self.arms if not a.covered)

    @property
    def ready(self) -> bool:
        return all(a.covered for a in self.arms if a.weight > 0)

    @property
    def verdict(self) -> str:
        return "READY" if self.ready else "NOT READY"

    def arm(self, label: str) -> Arm:
        for a in self.arms:
            if a.label == label:
                return a
        raise KeyError(f"{self.flag} has no arm {label!r}; arms: {', '.join(a.label for a in self.arms)}")

    def to_dict(self) -> dict[str, Any]:
        return {"flag": self.flag, "ready": self.ready, "untested_traffic": self.untested_traffic, "arms": [a.to_dict() for a in self.arms]}


def _arms(states: list[FlagState]) -> list[Arm]:
    return [
        Arm(s.label, float(s.weight or 0), s.covered, s.hits, s.kind == "default")
        for s in states
        if s.kind in ("default", "variant") and s.weight is not None
    ]


def experiments(report: Report) -> list[Experiment]:
    """Multivariate flags that production actually serves (stale flags are not experiments)."""
    out = []
    for f in report.live_flags:
        if any(s.kind == "variant" for s in f.states):
            out.append(Experiment(f.flag, _arms(f.states)))
    return out


def find(report: Report, flag: str) -> Experiment:
    for e in experiments(report):
        if e.flag == flag:
            return e
    names = ", ".join(e.flag for e in experiments(report)) or "none"
    raise KeyError(f"{flag!r} is not a multivariate flag in this environment (experiments: {names})")


def ramp(exp: Experiment, label: str, percent: float) -> dict[str, Any]:
    """Move one arm to ``percent``. Like Flagsmith, the control arm absorbs the difference."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    target = exp.arm(label)
    if target.control:
        raise ValueError(f"{label!r} is the control arm; in Flagsmith the control gets whatever the variants leave over. Ramp a variant instead.")
    control = next(a for a in exp.arms if a.control)
    delta = percent - target.weight
    if control.weight - delta < -1e-9:
        others = sum(a.weight for a in exp.arms if not a.control and a is not target)
        raise ValueError(f"{label!r} can go up to {100 - others:g}% (the other variants already take {others:g}%)")
    after = {a.label: a.weight for a in exp.arms}
    after[label] = percent
    after[control.label] = round(control.weight - delta, 6)
    untested_after = sum(w for a in exp.arms if not a.covered for w in [after[a.label]])
    return {
        "flag": exp.flag,
        "arm": label,
        "from": target.weight,
        "to": percent,
        "arm_tested": target.covered,
        "weights_after": after,
        "untested_before": exp.untested_traffic,
        "untested_after": untested_after,
        "safe": untested_after == 0,
    }


def splits(report: Report) -> dict[str, dict[str, float]]:
    return {e.flag: {a.label: a.weight for a in e.arms} for e in experiments(report)}


def split_changes(report: Report, base_splits: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    """Arms whose traffic weight differs from the base branch's report (i.e. changed in the dashboard)."""
    out = []
    for e in experiments(report):
        before = base_splits.get(e.flag)
        if before is None:
            continue
        for a in e.arms:
            old = before.get(a.label, 0.0)
            if abs(old - a.weight) > 1e-9:
                out.append({"flag": e.flag, "arm": a.label, "before": old, "after": a.weight, "tested": a.covered})
    return out


# --------------------------------------------------------------------------- rendering


def terminal(report: Report, show_covered: bool = True) -> str:
    exps = [e for e in experiments(report) if show_covered or not e.ready]
    if not exps:
        return ""
    lines = ["Experiments (multivariate flags):"]
    for e in exps:
        shown = [a for a in e.arms if show_covered or not a.covered]
        arms = " | ".join(f"{a.label} {_pct(a.weight)} {'tested' if a.covered else 'NOT TESTED'}" for a in shown)
        tail = "" if e.ready else f"  -> {_pct(e.untested_traffic)} of traffic runs untested code"
        lines.append(f"  {e.flag}: {e.verdict}  [{arms}]{tail}")
    return "\n".join(lines)


def markdown(report: Report, only_flags: set[str] | None = None) -> str:
    exps = [e for e in experiments(report) if only_flags is None or e.flag in only_flags]
    if not exps:
        return ""
    lines = ["### 🧪 Experiment readiness", "", "| Experiment | Arm | Traffic | Tested |", "|---|---|---|---|"]
    for e in exps:
        badge = "✅ ready to ramp" if e.ready else f"⛔ not ready: {_pct(e.untested_traffic)} of traffic untested"
        for i, a in enumerate(e.arms):
            name = f"`{e.flag}`<br>{badge}" if i == 0 else ""
            arm = f"`{a.label}`" + (" (control)" if a.control else "")
            lines.append(f"| {name} | {arm} | {_pct(a.weight)} | {'✅' if a.covered else '❌'} |")
    lines.append("")
    return "\n".join(lines)


def markdown_split_changes(changes: list[dict[str, Any]]) -> str:
    if not changes:
        return ""
    items = ", ".join(
        f"`{c['flag']}` → `{c['arm']}` {_pct(c['before'])} → {_pct(c['after'])}" + ("" if c["tested"] else " (**untested**)")
        for c in changes
    )
    return f"🧪 **Experiment split changed in Flagsmith since the base branch:** {items}\n"


def ramp_text(r: dict[str, Any]) -> str:
    w = ", ".join(f"{k} {_pct(v)}" for k, v in r["weights_after"].items())
    head = f"Ramp {r['flag']} / {r['arm']}: {_pct(r['from'])} -> {_pct(r['to'])}   (split after: {w})"
    if r["safe"]:
        return head + "\nSAFE: every arm that would get traffic has been run by a test."
    why = "" if r["arm_tested"] else f" '{r['arm']}' has never been run by a test."
    return head + f"\nNOT SAFE: {_pct(r['untested_after'])} of traffic would run untested code (now {_pct(r['untested_before'])}).{why}"


__all__ = ["Arm", "Experiment", "FlagSummary", "experiments", "find", "ramp", "splits", "split_changes"]
