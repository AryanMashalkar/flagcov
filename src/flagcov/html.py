"""Self-contained HTML dashboard (one file, no external assets): headline numbers, experiment
split bars, every flag state, policy results and the coverage trend from history."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

from flagcov import __version__
from flagcov.analyze import Report, _pct

CSS = """
:root{--bg:#0b0f19;--panel:#121826;--line:#252d3d;--text:#e6edf3;--muted:#8b949e;--green:#3fb950;--red:#ff5f56;--amber:#d29922;--violet:#7b5cff;--cyan:#79c0ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 -apple-system,Segoe UI,Inter,Roboto,sans-serif}
main{max-width:1180px;margin:0 auto;padding:32px 24px 64px}
header{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:24px}
h1{font-size:28px;margin:0}h1 .cov{color:var(--red)}h2{font-size:18px;margin:36px 0 12px}
.sub{color:var(--muted)}code,.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px}
.kpi b{display:block;font-size:34px;line-height:1.1}.kpi span{color:var(--muted);font-size:13px}
.good{color:var(--green)}.bad{color:var(--red)}.warn{color:var(--amber)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:12px}
.exp-head{display:flex;align-items:center;gap:12px;margin-bottom:12px;flex-wrap:wrap}
.pill{font-weight:800;font-size:12px;letter-spacing:1px;border-radius:999px;padding:3px 10px;border:1.5px solid}
.pill.ok{color:var(--green);border-color:var(--green)}.pill.no{color:var(--red);border-color:var(--red)}
.bar{display:flex;height:42px;border-radius:10px;overflow:hidden;border:1px solid var(--line)}
.bar div{display:flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap;overflow:hidden;font-size:13px;font-weight:700;border-right:2px solid var(--bg)}
.bar .t{background:rgba(63,185,80,.18);color:var(--green)}.bar .u{background:rgba(255,95,86,.28);color:var(--red)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:hidden}
th,td{text-align:left;padding:9px 14px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--muted);font-weight:600;font-size:13px}
tr:last-child td{border-bottom:none}.tag{font-size:12px;color:var(--muted)}
ul{margin:6px 0 0 18px;padding:0}footer{margin-top:40px;color:var(--muted);font-size:13px}
a{color:var(--cyan)}svg text{fill:var(--muted);font-size:11px}
"""


def _e(x: Any) -> str:
    return html.escape(str(x))


def _trend_svg(rows: list[dict[str, Any]]) -> str:
    rows = rows[-40:]
    if len(rows) < 2:
        return '<p class="sub">The trend appears after two runs with <code>--history</code>.</p>'
    w, h, pad = 1100, 180, 28
    n = len(rows)
    x = lambda i: pad + i * (w - 2 * pad) / (n - 1)  # noqa: E731
    y = lambda v: h - pad - (v / 100) * (h - 2 * pad)  # noqa: E731

    def line(key: str, color: str) -> str:
        pts = " ".join(f"{x(i):.1f},{y(float(r.get(key, 0))):.1f}" for i, r in enumerate(rows))
        return f'<polyline fill="none" stroke="{color}" stroke-width="2.5" points="{pts}"/>'

    grid = "".join(f'<line x1="{pad}" x2="{w - pad}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#252d3d"/><text x="2" y="{y(v) + 4:.1f}">{v}%</text>' for v in (0, 50, 100))
    labels = f'<text x="{pad}" y="{h - 6}">{_e(rows[0].get("commit", ""))}</text><text x="{w - pad - 50}" y="{h - 6}">{_e(rows[-1].get("commit", ""))}</text>'
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Flag coverage over time">{grid}'
            f'{line("state_coverage", "#3fb950")}{line("untested_traffic", "#ff5f56")}{labels}</svg>'
            '<p class="sub"><span class="good">━</span> flag states tested &nbsp; <span class="bad">━</span> untested traffic (worst flag)</p>')


def dashboard(report: Report, history: list[dict[str, Any]] | None = None, violations: list[Any] | None = None, title: str = "FlagCov") -> str:
    from flagcov.experiments import experiments

    exps = experiments(report)
    ready = sum(e.ready for e in exps)
    cov_cls = "good" if report.state_coverage >= 90 else "warn" if report.state_coverage >= 70 else "bad"
    ut_cls = "good" if report.untested_traffic == 0 else "bad"
    worst = report.worst_flag
    kpis = [
        (f'<b class="{cov_cls}">{report.state_coverage:.0f}%</b><span>of flag states tested</span>'),
        (f'<b class="{ut_cls}">{_pct(report.untested_traffic)}</b><span>worst untested traffic'
         + (f" (<code>{_e(worst.flag)}</code>)" if worst and worst.untested_traffic else "") + "</span>"),
        (f'<b class="{"good" if ready == len(exps) else "bad"}">{ready}/{len(exps)}</b><span>experiments ready to ramp</span>'),
        (f'<b>{len(report.fully_tested)}/{len(report.live_flags)}</b><span>live flags fully tested</span>'),
    ]
    out = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>{_e(title)}: flag coverage</title><style>{CSS}</style></head><body><main>",
        f"<header><div><h1>🚩 Flag<span class='cov'>Cov</span> dashboard</h1><div class='sub'>Environment <b>{_e(report.environment or '-')}</b> · "
        f"{report.records} flag evaluations recorded · generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</div></div>"
        "<div class='sub'>Experiment safety for Flagsmith</div></header>",
        "<section class='kpis'>" + "".join(f"<div class='kpi'>{k}</div>" for k in kpis) + "</section>",
    ]

    if violations is not None:
        if violations:
            items = "".join(f"<li><b>{_e(v.rule)}</b>: {_e(v.message.replace('`', ''))}</li>" for v in violations)
            out.append(f"<h2>Policy</h2><div class='card'><span class='pill no'>{len(violations)} RULE(S) BROKEN</span><ul>{items}</ul></div>")
        else:
            out.append("<h2>Policy</h2><div class='card'><span class='pill ok'>ALL RULES PASS</span></div>")

    out.append("<h2>🧪 Experiments</h2>")
    if not exps:
        out.append("<p class='sub'>No multivariate flags in this environment.</p>")
    for e in exps:
        segs = "".join(
            f"<div class='{'t' if a.covered else 'u'}' style='width:{a.weight}%' title='{_e(a.label)} {_pct(a.weight)}'>"
            + (f"<span class='mono'>{_e(a.label)}</span> {_pct(a.weight)} " if a.weight >= 12 else "")
            + ("✓" if a.covered else "✗") + "</div>"
            for a in e.arms if a.weight > 0
        )
        missing = ", ".join(f"<code>{_e(a.label)}</code> {_pct(a.weight)}" for a in e.arms if not a.covered and a.weight > 0)
        pill = "<span class='pill ok'>READY TO RAMP</span>" if e.ready else "<span class='pill no'>NOT READY</span>"
        note = f"<span class='sub'>never tested: {missing}</span>" if missing else ""
        ramp = (f"<div class='sub' style='margin-top:10px'>Check a ramp before you change it in Flagsmith: "
                f"<code>flagcov ramp {_e(e.flag)} &lt;arm&gt; &lt;percent&gt;</code></div>")
        out.append(f"<div class='card'><div class='exp-head'><code style='font-size:16px'>{_e(e.flag)}</code>{pill}{note}</div><div class='bar'>{segs}</div>{ramp}</div>")

    out.append("<h2>Every flag state production can serve</h2><table><tr><th>Flag</th><th>State</th><th>Status</th><th>Who gets it</th><th>Tests</th></tr>")
    for f in report.flags:
        for s in f.states:
            if f.stale and s.kind == "kill_switch":
                continue
            if f.stale:
                status = "<span class='warn'>stale: no code reads it</span>"
            elif s.covered:
                status = "<span class='good'>tested</span>"
            elif s.kind == "kill_switch":
                status = "<span class='warn'>kill switch never tested</span>"
            else:
                status = "<span class='bad'>NOT TESTED</span>"
            tests = "<br>".join(f"<span class='tag mono'>{_e(t)}</span>" for t in s.tests[:3]) or "<span class='tag'>-</span>"
            out.append(f"<tr><td><code>{_e(f.flag)}</code></td><td><code>{_e(s.label)}</code></td><td>{status}</td><td>{_e(s.where)}</td><td>{tests}</td></tr>")
    out.append("</table>")

    extra = []
    if report.unknown_flags:
        extra.append("<li>❓ <b>Read in code but missing from Flagsmith:</b> " + ", ".join(f"<code>{_e(k)}</code> ({_e(v[0])})" for k, v in report.unknown_flags.items()) + "</li>")
    if report.unreferenced_flags:
        extra.append("<li>🧹 <b>In Flagsmith but never read in code:</b> " + ", ".join(f"<code>{_e(k)}</code>" for k in report.unreferenced_flags) + "</li>")
    if extra:
        out.append("<h2>Housekeeping</h2><div class='card'><ul>" + "".join(extra) + "</ul></div>")

    if history is not None:
        out.append("<h2>Trend</h2><div class='card'>" + _trend_svg(history) + "</div>")

    out.append(f"<footer>Generated by <a href='https://github.com/AryanMashalkar/flagcov'>FlagCov</a> {__version__} from the live Flagsmith environment document.</footer>")
    out.append("</main></body></html>")
    return "\n".join(out)
