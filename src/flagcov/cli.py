"""``flagcov`` command line.

    flagcov fetch  --api-url http://localhost:8000/api/v1/ --key ser.xxx -o environment.json
    flagcov report --env environment.json [--evaluations .flagcov/evaluations.json] [--scan src] [--format table|md|json]
    flagcov scan   src/
    flagcov segments --env environment.json --api-url URL --environment ENV_KEY --admin-api-key KEY -o shares.json
    flagcov history .flagcov/history.jsonl
    flagcov experiments --env environment.json              # every arm of every A/B test tested?
    flagcov ramp checkout_flow express 50 --env environment.json   # safe to ramp in Flagsmith?
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from flagcov import __version__
from flagcov.analyze import analyze
from flagcov.environment import EnvironmentError_, load_document
from flagcov.recorder import Recorder


def _build(args: argparse.Namespace):
    doc = load_document(args.env, args.key, args.api_url)
    records = Recorder.load_many(args.evaluations or [".flagcov/evaluations.json"])
    referenced = None
    if args.scan:
        from flagcov.scan import scan_paths

        referenced = scan_paths(args.scan)
    shares = None
    if args.segment_shares:
        from flagcov.segments import load_shares

        shares = load_shares(args.segment_shares)
    return analyze(doc, records, referenced, shares)


def _experiments(args: argparse.Namespace) -> int:
    from flagcov import experiments as ex

    report = _build(args)
    exps = ex.experiments(report)
    if args.json:
        print(json.dumps([e.to_dict() for e in exps], indent=2))
    else:
        print(ex.terminal(report) or "No multivariate flags (experiments) in this environment.")
    return 0 if all(e.ready for e in exps) or not args.fail_not_ready else 2


def _ramp(args: argparse.Namespace) -> int:
    from flagcov import experiments as ex

    try:
        result = ex.ramp(ex.find(_build(args), args.flag), args.arm, args.percent)
    except (KeyError, ValueError) as exc:
        print(f"flagcov: {exc.args[0]}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2) if args.json else ex.ramp_text(result))
    return 0 if result["safe"] else 2


def _watch(args: argparse.Namespace) -> int:  # pragma: no cover - long-running loop, Guard is unit-tested
    from flagcov.watch import Guard, run

    referenced = None
    if args.scan:
        from flagcov.scan import scan_paths

        referenced = scan_paths(args.scan)
    shares = None
    if args.segment_shares:
        from flagcov.segments import load_shares

        shares = load_shares(args.segment_shares)
    records = Recorder.load_many(args.evaluations or [".flagcov"])
    guard = Guard(lambda: load_document(args.env, args.key, args.api_url), records, referenced, shares,
                  notify_url=args.notify_url, log_path=args.log, out=lambda line: print(line, flush=True))
    return run(guard, args.host, args.port, args.poll, args.secret)


def _report(args: argparse.Namespace) -> int:
    doc = load_document(args.env, args.key, args.api_url)
    records = Recorder.load_many(args.evaluations or [".flagcov/evaluations.json"])
    referenced = None
    if args.scan:
        from flagcov.scan import scan_paths

        referenced = scan_paths(args.scan)
    shares = None
    if args.segment_shares:
        from flagcov.segments import load_shares

        shares = load_shares(args.segment_shares)
    report = analyze(doc, records, referenced, shares)
    from flagcov import report as render

    delta = None
    if args.baseline:
        from flagcov.history import compare, load_baseline

        base = load_baseline(args.baseline)
        delta = compare(report, base) if base else None
    if args.history:
        from flagcov.history import append

        append(report, args.history)

    violations = None
    policy_path = args.policy or (".flagcov.toml" if Path(".flagcov.toml").is_file() else None)
    if policy_path:
        from flagcov.policy import check, load

        violations = check(report, load(policy_path))
    history_rows = None
    if args.history:
        from flagcov.history import read

        history_rows = read(args.history)

    changed = set(args.only_flags.split(",")) if args.only_flags else None
    if args.diff_base:
        from flagcov.scan import changed_flags

        changed = (changed or set()) | changed_flags(args.diff_base)
    if args.out:
        render.write_all(report, args.out, delta, violations, history_rows)
    if args.format == "md":
        print(render.markdown(report, changed, delta, violations))
    elif args.format == "html":
        from flagcov.html import dashboard

        print(dashboard(report, history_rows, violations))
    elif args.format == "sarif":
        from flagcov.sarif import sarif

        print(json.dumps(sarif(report), indent=2))
    elif args.format == "json":
        print(json.dumps(report.to_dict(), indent=2, default=str))
    elif args.format == "stubs":
        print(render.stubs(report, changed))
    else:
        print(render.terminal(report, show_covered=not args.untested_only))
        if violations is not None:
            from flagcov.policy import terminal as policy_terminal

            print()
            print(policy_terminal(violations))
    if args.fail_untested is not None and report.untested_traffic > args.fail_untested:
        print(f"FAIL: untested production traffic {report.untested_traffic:.1f}% > {args.fail_untested}%", file=sys.stderr)
        return 2
    if violations:
        if args.format not in ("table",):
            from flagcov.policy import terminal as policy_terminal

            print(policy_terminal(violations), file=sys.stderr)
        return 2
    return 0


def _segments(args: argparse.Namespace) -> int:
    import os

    from flagcov.segments import admin_auth, fetch_identities, shares_from_identities

    doc = load_document(args.env, args.key, args.api_url)
    auth = admin_auth(args.admin_token or os.environ.get("FLAGSMITH_ADMIN_TOKEN"), args.admin_api_key or os.environ.get("FLAGSMITH_ADMIN_API_KEY"))
    api_url = args.api_url or os.environ.get("FLAGSMITH_API_URL") or "http://localhost:8000/api/v1/"
    env_key = args.environment or os.environ.get("FLAGSMITH_CLIENT_KEY") or ""
    identities = fetch_identities(api_url, env_key, auth, limit=args.limit)
    result = shares_from_identities(doc, identities)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    sizes = ", ".join(f"{k}: {v:.1f}%" for k, v in result["segments"].items()) or "no segments"
    print(f"Measured {result['identities']} identities -> {sizes}. Saved to {args.output}")
    return 0


def _history(args: argparse.Namespace) -> int:
    from flagcov.history import trend

    print(trend(args.path, args.last))
    return 0


def _fetch(args: argparse.Namespace) -> int:
    doc = load_document(None, args.key, args.api_url)
    Path(args.output).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(f"Saved environment document '{doc.get('name', '')}' ({len(doc['feature_states'])} flags) to {args.output}")
    return 0


def _scan(args: argparse.Namespace) -> int:
    from flagcov.scan import scan_paths

    refs = scan_paths(args.paths)
    if args.json:
        print(json.dumps(refs, indent=2))
    else:
        for key, where in refs.items():
            print(f"{key}  ({len(where)}x)  {where[0]}")
        print(f"\n{len(refs)} flag keys found")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="flagcov", description="Code coverage for feature flags (Flagsmith).")
    parser.add_argument("--version", action="version", version=f"flagcov {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def env_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--key", help="Server-side environment key (or FLAGSMITH_SERVER_KEY)")
        p.add_argument("--api-url", help="Flagsmith API URL, e.g. http://localhost:8000/api/v1/ (or FLAGSMITH_API_URL)")

    r = sub.add_parser("report", help="Report flag coverage from recorded evaluations")
    r.add_argument("--env", help="Environment document JSON file (omit to fetch from the API)")
    env_args(r)
    r.add_argument("--evaluations", action="append", help="Evaluations file or directory (repeatable; merges Python + JavaScript runs). Default .flagcov/evaluations.json")
    r.add_argument("--segment-shares", help="Segment sizes JSON (from `flagcov segments`, or hand-written {\"enterprise\": 4})")
    r.add_argument("--baseline", help="report.json from the base branch, to show what changed")
    r.add_argument("--history", help="Append this run to a JSON-lines history file")
    r.add_argument("--scan", action="append", help="Source path to scan for flag keys (repeatable)")
    r.add_argument("--format", choices=["table", "md", "json", "stubs", "html", "sarif"], default="table")
    r.add_argument("--policy", help="Team rules file (default: .flagcov.toml in the current directory, if present)")
    r.add_argument("--only-flags", help="Comma-separated flags to focus on (e.g. flags touched by a PR)")
    r.add_argument("--diff-base", help="Focus on flags touched since this git ref (e.g. origin/main)")
    r.add_argument("--untested-only", action="store_true")
    r.add_argument("--out", help="Also write report.json, report.md, badge.svg and stubs here")
    r.add_argument("--fail-untested", type=float, help="Exit 2 if untested production traffic is above this percent")
    r.set_defaults(func=_report)

    def source_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--env", help="Environment document JSON file (omit to fetch from the API)")
        env_args(p)
        p.add_argument("--evaluations", action="append", help="Evaluations file or directory (repeatable). Default .flagcov/evaluations.json")
        p.add_argument("--scan", action="append", help="Source path to scan for flag keys (repeatable)")
        p.add_argument("--segment-shares", help="Segment sizes JSON")
        p.add_argument("--json", action="store_true")

    e = sub.add_parser("experiments", help="Is every arm of every experiment (multivariate flag) tested? Ready to ramp?")
    source_args(e)
    e.add_argument("--fail-not-ready", action="store_true", help="Exit 2 if any experiment has an untested arm with traffic")
    e.set_defaults(func=_experiments)

    rp = sub.add_parser("ramp", help="Before changing a split in Flagsmith: how much traffic would hit untested code?")
    rp.add_argument("flag")
    rp.add_argument("arm")
    rp.add_argument("percent", type=float)
    source_args(rp)
    rp.set_defaults(func=_ramp)

    w = sub.add_parser("watch", help="Real-time guard: re-check experiments whenever a flag changes in Flagsmith (webhook or polling)")
    source_args(w)
    w.add_argument("--host", default="0.0.0.0")
    w.add_argument("--port", type=int, default=8787)
    w.add_argument("--poll", type=float, help="Also re-check every N seconds (for setups without webhooks)")
    w.add_argument("--notify-url", help="Slack-compatible incoming webhook to post alerts to")
    w.add_argument("--log", help="Append every change/alert as JSON lines to this file")
    w.add_argument("--secret", help="Flagsmith webhook secret: reject requests whose X-Flagsmith-Signature doesn't match")
    w.set_defaults(func=_watch)

    f = sub.add_parser("fetch", help="Download the environment document from Flagsmith")
    env_args(f)
    f.add_argument("-o", "--output", default="environment.json")
    f.set_defaults(func=_fetch)

    g = sub.add_parser("segments", help="Measure segment sizes from the identities stored in Flagsmith (Admin API)")
    g.add_argument("--env", help="Environment document JSON (omit to fetch with --key/--api-url)")
    env_args(g)
    g.add_argument("--environment", help="Environment (client) key whose identities to read (or FLAGSMITH_CLIENT_KEY)")
    g.add_argument("--admin-api-key", help="Organisation API key (or FLAGSMITH_ADMIN_API_KEY)")
    g.add_argument("--admin-token", help="User API token (or FLAGSMITH_ADMIN_TOKEN)")
    g.add_argument("--limit", type=int, default=5000)
    g.add_argument("-o", "--output", default="segment-shares.json")
    g.set_defaults(func=_segments)

    h = sub.add_parser("history", help="Show flag coverage over time from a history file")
    h.add_argument("path", nargs="?", default=".flagcov/history.jsonl")
    h.add_argument("--last", type=int, default=20)
    h.set_defaults(func=_history)

    s = sub.add_parser("scan", help="List flag keys read in source code")
    s.add_argument("paths", nargs="+")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=_scan)

    args = parser.parse_args(argv)
    # Reports contain emoji (Markdown, HTML, SARIF messages). Legacy consoles such as Windows
    # cp1252 can't encode them, so always write UTF-8 rather than crash mid-report.
    for stream in (sys.stdout, sys.stderr):
        if (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):  # pragma: no cover - stream already in use / not reconfigurable
                pass
    try:
        return args.func(args)
    except EnvironmentError_ as exc:
        print(f"flagcov: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
