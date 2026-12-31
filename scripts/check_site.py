#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Football Pulse — live site health check (used by .github/workflows/monitor.yml).

Fetches the public site and its core assets, then verifies:
  * every core asset returns HTTP 200 (index, app.js, styles.css, data JSONs,
    og-image.jpg, robots.txt, sitemap.xml, llms.txt, manifest, icons),
  * data/predictions.json is valid JSON and fresh (meta.readAt not older than
    --max-age-hours, default 6h — the updater runs ~every 2 hours and hourly
    attempts catch up a delayed cron slot),
  * data/history.json is valid JSON with entries,
  * the homepage really is the MatchPick page (title text present),
  * https://www.matchpick.us.ci/ answers with a valid TLS certificate — a
    failure here is reported as a WARNING, not an alert: DNS for www is right
    but GitHub Pages' managed certificate for this project covers the apex
    only, so the www TLS mismatch is a known GitHub-side limitation.

Cache-busting query strings are appended so GitHub Pages' 10-minute CDN cache
never returns stale data to the monitor.

Exit code 0 = healthy, 1 = problems found. --json writes a machine-readable
result file for the workflow to turn into an Issue.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

SITE = "https://matchpick.us.ci"
WWW = "https://www.matchpick.us.ci/"
UA = "FootballPulse-Monitor/1.0 (static site health check; GitHub Actions)"

ASSETS = [
    "/",
    "/app.js",
    "/styles.css",
    "/data/predictions.json",
    "/data/history.json",
    "/og-image.jpg",
    "/robots.txt",
    "/sitemap.xml",
    "/llms.txt",
    "/manifest.webmanifest",
    "/icons/icon-192.png",
    "/icons/teams/101.png",
]


def fetch(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), resp.geturl()
    except urllib.error.HTTPError as exc:
        return exc.code, b"", url
    except Exception as exc:  # TLS error, timeout, DNS, …
        return None, f"{type(exc).__name__}: {exc}".encode(), url


def cache_bust(url: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}nocache={int(time.time() * 1000)}"


def check_once(max_age_hours: float) -> dict:
    problems: list[str] = []
    warnings: list[str] = []
    details: dict = {}

    for path in ASSETS:
        status, body, _ = fetch(cache_bust(SITE + path))
        if status != 200:
            msg = status if status is not None else body.decode("utf-8", "replace")[:160]
            details[path] = msg
            problems.append(f"`{path}` → {msg}")
            continue
        details[path] = f"200 ({len(body)} bytes)"
        if path == "/" and ("matchpick.us.ci" not in body.decode("utf-8", "replace")):
            problems.append("homepage HTML does not look like the MatchPick page (canonical domain missing)")
        if path == "/og-image.jpg" and len(body) < 10_000:
            problems.append(f"og-image.jpg is suspiciously small ({len(body)} bytes)")

    # ---- data freshness ----------------------------------------------------
    status, body, _ = fetch(cache_bust(SITE + "/data/predictions.json"))
    if status == 200:
        try:
            payload = json.loads(body.decode("utf-8"))
            meta = payload.get("meta") or {}
            read_at_raw = meta.get("readAt")
            read_at = datetime.strptime(read_at_raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            age_h = (datetime.now(timezone.utc) - read_at).total_seconds() / 3600.0
            details["data.readAt"] = read_at_raw
            details["data.ageHours"] = round(age_h, 2)
            details["data.matches"] = payload.get("total")
            if age_h > max_age_hours:
                problems.append(
                    f"data is stale: predictions.json meta.readAt={read_at_raw} "
                    f"({age_h:.1f}h old, limit {max_age_hours}h)"
                )
            elif age_h < -0.5:
                problems.append(f"predictions.json meta.readAt is in the future ({read_at_raw})")
        except Exception as exc:  # noqa: BLE001 - report any parse problem as a site problem
            problems.append(f"predictions.json is not valid/expected JSON: {exc}")
            details["data.readAt"] = "unparseable"

    status, body, _ = fetch(cache_bust(SITE + "/data/history.json"))
    if status == 200:
        try:
            hist = json.loads(body.decode("utf-8"))
            entries = hist.get("entries")
            details["history.entries"] = len(entries) if isinstance(entries, dict) else 0
            if not isinstance(entries, dict) or not entries:
                problems.append("history.json has no prediction entries")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"history.json is not valid JSON: {exc}")

    # ---- www variant + TLS ------------------------------------------------
    status, body, final_url = fetch(cache_bust(WWW))
    details["www"] = f"{status} → {final_url}" if status is not None else body.decode("utf-8", "replace")[:160]
    if status != 200:
        warnings.append(f"https://www.matchpick.us.ci/ → {details['www']}")

    return {"ok": not problems, "problems": problems, "warnings": warnings, "details": details,
            "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-age-hours", type=float, default=6.0)
    ap.add_argument("--retries", type=int, default=1, help="extra attempts when problems are found")
    ap.add_argument("--delay", type=int, default=30, help="seconds between attempts")
    ap.add_argument("--json", dest="json_path", help="write the result as JSON to this path")
    args = ap.parse_args()

    result: dict = {}
    attempts = args.retries + 1
    for attempt in range(1, attempts + 1):
        result = check_once(args.max_age_hours)
        result["attempt"] = attempt
        if result["ok"]:
            break
        if attempt < attempts:
            print(f"[check_site] attempt {attempt}/{attempts} found problems, retrying in {args.delay}s …",
                  file=sys.stderr)
            time.sleep(args.delay)

    print(f"[check_site] ok={result['ok']} attempt={result.get('attempt')} checkedAt={result['checkedAt']}")
    for key, val in result["details"].items():
        print(f"  {key}: {val}")
    for problem in result["problems"]:
        print(f"  PROBLEM: {problem}", file=sys.stderr)
    for warning in result.get("warnings", []):
        print(f"  WARNING: {warning}", file=sys.stderr)

    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
