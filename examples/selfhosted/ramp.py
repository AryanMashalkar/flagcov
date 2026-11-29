"""Act like a teammate in the Flagsmith dashboard: (optionally) register an environment webhook,
then change an experiment's split through Flagsmith's REST API. Used by CI to prove that
`flagcov watch` catches a dashboard change in real time.

    python examples/selfhosted/ramp.py --arm express --percent 50 [--webhook http://host:8787/flagsmith-webhook]

Reads FLAGSMITH_API_URL, FLAGSMITH_ADMIN_TOKEN, FLAGSMITH_CLIENT_KEY and
FLAGSMITH_CHECKOUT_FEATURE_ID (written by seed.py into .selfhosted.env).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def call(method: str, path: str, body: dict | None = None) -> dict:
    url = os.environ["FLAGSMITH_API_URL"].rstrip("/") + "/" + path.lstrip("/")
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Token " + os.environ["FLAGSMITH_ADMIN_TOKEN"])
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{method} {path} -> HTTP {exc.code}: {exc.read().decode(errors='replace')[:800]}") from None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--percent", type=float, required=True)
    ap.add_argument("--webhook", help="Register this URL as an environment webhook first")
    args = ap.parse_args()
    env = os.environ["FLAGSMITH_CLIENT_KEY"]
    feature = os.environ["FLAGSMITH_CHECKOUT_FEATURE_ID"]

    if args.webhook:
        hook = call("POST", f"environments/{env}/webhooks/", {"url": args.webhook, "enabled": True})
        print(f"Registered environment webhook {hook.get('id')} -> {args.webhook}")

    page = call("GET", f"environments/{env}/featurestates/?feature={feature}")
    fs = next(s for s in page.get("results", page) if not s.get("feature_segment") and not s.get("identity"))
    values = fs["multivariate_feature_state_values"]
    options = {o["id"]: o for o in call("GET", f"projects/{os.environ['FLAGSMITH_PROJECT_ID']}/features/{feature}/mv-options/").get("results", [])}
    for v in values:
        opt = options.get(v["multivariate_feature_option"], {})
        if args.arm in (opt.get("string_value"), opt.get("key")):
            print(f"Ramping {args.arm}: {v['percentage_allocation']}% -> {args.percent:g}%")
            v["percentage_allocation"] = args.percent
            break
    else:
        raise SystemExit(f"arm {args.arm!r} not found in {[o.get('string_value') for o in options.values()]}")
    body = {k: fs[k] for k in ("enabled", "feature", "environment", "feature_state_value") if k in fs}
    body["multivariate_feature_state_values"] = values
    updated = call("PUT", f"environments/{env}/featurestates/{fs['id']}/", body)
    print("Split now:", [(v["multivariate_feature_option"], v["percentage_allocation"]) for v in updated.get("multivariate_feature_state_values", [])])
    return 0


if __name__ == "__main__":
    sys.exit(main())
