"""How much of your user base does each segment actually cover?

Flagsmith's environment document has segment *rules*, not segment *sizes*. FlagCov can measure
sizes from the identities stored in your (self-hosted) Flagsmith: it pages through them with the
Admin API, evaluates every identity against every segment with Flagsmith's own engine, and
records the share of identities in each segment. Teams can also state shares by hand in JSON.

Share file format (both sources)::

    {"source": "identities", "identities": 50, "segments": {"enterprise": 4.0}}

or simply ``{"enterprise": 4.0}``.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from flagcov.analyze import _SegmentMatcher
from flagcov.environment import EnvironmentError_
from flagcov.recorder import Record


def segment_names(doc: dict[str, Any]) -> list[str]:
    return [s.get("name") for s in (doc.get("project") or {}).get("segments", []) if s.get("name")]


def shares_from_identities(doc: dict[str, Any], identities: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Percent of the given identities that fall into each segment (Flagsmith's own engine)."""
    matcher = _SegmentMatcher(doc)
    if not matcher.available:
        raise EnvironmentError_("Measuring segment sizes needs Flagsmith's engine: pip install 'flagcov[flagsmith]'")
    names = segment_names(doc)
    counts = {n: 0 for n in names}
    total = 0
    for ident in identities:
        total += 1
        rec = Record(flag="", value=None, value_type="", targeting_key=str(ident.get("identifier") or f"id-{total}"), traits=dict(ident.get("traits") or {}))
        for seg in matcher.segments_for(rec) or set():
            if seg in counts:
                counts[seg] += 1
    shares = {n: (100.0 * c / total if total else 0.0) for n, c in counts.items()}
    return {"source": "identities", "identities": total, "segments": shares}


def load_shares(path: str | Path) -> dict[str, float]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    raw = data.get("segments", data) if isinstance(data, dict) else {}
    return {str(k): float(v) for k, v in raw.items() if isinstance(v, (int, float))}


# --------------------------------------------------------------------------- Admin API


def _get(url: str, auth: str, timeout: float = 20) -> Any:
    req = urllib.request.Request(url, headers={"Authorization": auth, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - user-supplied API URL
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise EnvironmentError_(f"Flagsmith Admin API returned HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise EnvironmentError_(f"Could not reach Flagsmith at {url}: {exc.reason}") from exc


def admin_auth(token: str | None = None, api_key: str | None = None) -> str:
    """Admin API credentials: a user token (``Token x``) or an organisation API key (``Api-Key x``)."""
    if api_key:
        return f"Api-Key {api_key}"
    if token:
        return f"Token {token}"
    raise EnvironmentError_("Measuring segment sizes needs Admin API access: --admin-api-key (or FLAGSMITH_ADMIN_API_KEY) or --admin-token.")


def _trait_value(trait: dict[str, Any]) -> Any:
    """Core API traits carry typed columns (string_value, integer_value, ...); edge/SDK shapes use trait_value."""
    if "trait_value" in trait:
        return trait["trait_value"]
    kind = {"unicode": "string_value", "int": "integer_value", "bool": "boolean_value", "float": "float_value"}.get(trait.get("value_type", ""))
    if kind:
        return trait.get(kind)
    return next((trait[k] for k in ("string_value", "integer_value", "boolean_value", "float_value") if trait.get(k) is not None), None)


def fetch_identities(api_url: str, environment_key: str, auth: str, limit: int = 5000) -> list[dict[str, Any]]:
    """Identities + traits for one environment (self-hosted / core identities API)."""
    base = api_url.rstrip("/") + f"/environments/{environment_key}/identities/"
    out: list[dict[str, Any]] = []
    url: str | None = base + "?page_size=100"
    while url and len(out) < limit:
        page = _get(url, auth)
        results = page.get("results", page) if isinstance(page, dict) else page
        for ident in results:
            traits = _get(f"{base}{ident['id']}/traits/", auth)
            traits = traits.get("results", traits) if isinstance(traits, dict) else traits
            out.append({"identifier": ident.get("identifier"), "traits": {t["trait_key"]: _trait_value(t) for t in traits}})
            if len(out) >= limit:
                break
        url = page.get("next") if isinstance(page, dict) else None
    return out
