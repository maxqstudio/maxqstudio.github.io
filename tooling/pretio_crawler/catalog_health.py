#!/usr/bin/env python3
"""Read-only HTTP reachability & expiry health checker for pretio/promos/catalog_app.json."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .models import USER_AGENT, parse_iso_day


def _check_one(item: dict[str, Any], today: str, timeout: int) -> dict[str, Any]:
    cid = item["id"]
    url = item["url"]
    ccs = sorted({loc["country_code"] for loc in item.get("locations", [])})
    country = ",".join(ccs)
    valid_until = parse_iso_day(item.get("valid_until"))
    is_expired = bool(valid_until and valid_until < today)

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*"}
    status: int | None = None
    error: str | None = None
    final_url = url

    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                final_url = resp.geturl()
                error = None
                break
        except urllib.error.HTTPError as exc:
            status = exc.code
            error = f"HTTP {exc.code}"
            if method == "HEAD" and exc.code in (403, 404, 405, 500, 501):
                continue
            break
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {str(exc)[:80]}"
            if method == "HEAD":
                continue
            break

    health = "ok"
    if is_expired:
        health = "expired"
    elif status is None or status >= 400:
        health = "blocked" if status in (403, 429) else "error"

    return {
        "id": cid,
        "country": country,
        "merchant": item.get("merchant", ""),
        "url": url,
        "final_url": final_url,
        "status": status,
        "health": health,
        "valid_until": valid_until,
        "error": error,
    }


def run_health_check(
    root: Path, *, timeout: int = 10, max_workers: int = 10
) -> list[dict[str, Any]]:
    cat_path = root / "pretio/promos/catalog_app.json"
    doc = json.loads(cat_path.read_bytes().decode("utf-8"))
    today = datetime.now(timezone.utc).date().isoformat()
    items = doc.get("items", [])

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_check_one, item, today, timeout) for item in items]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda r: (r["health"] == "ok", r["country"], r["id"]))
    return results


def render_report(results: list[dict[str, Any]]) -> str:
    total = len(results)
    ok = sum(1 for r in results if r["health"] == "ok")
    blocked = sum(1 for r in results if r["health"] == "blocked")
    expired = sum(1 for r in results if r["health"] == "expired")
    errors = sum(1 for r in results if r["health"] == "error")

    lines = [
        "## Pretio Catalog Promo Health Check",
        "",
        f"- **Checked at:** `{datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')}`",
        f"- **Total active catalogs:** `{total}` (`{ok}` ok, `{blocked}` bot-blocked 403/429, `{expired}` expired, `{errors}` errors)",
        "",
    ]
    attention = [r for r in results if r["health"] != "ok"]
    if attention:
        lines.extend(
            [
                "### Catalogs Needing Attention",
                "| Country | Catalog ID | Merchant | Health | Status | Note |",
                "|---|---|---|---|---:|---|",
            ]
        )
        for r in attention:
            lines.append(
                f"| `{r['country']}` | `{r['id']}` | {r['merchant']} | `{r['health']}` | "
                f"{r['status'] or '-'} | {r['error'] or (r['valid_until'] or '')} |"
            )
    else:
        lines.append("All catalog URLs responded cleanly with no expired entries.")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument("--timeout", type=int, default=10)
    parser.add_argument("--summary-md", type=Path, default=None)
    args = parser.parse_args()

    results = run_health_check(args.root, timeout=args.timeout)
    md = render_report(results)
    if args.summary_md:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        args.summary_md.write_text(md, encoding="utf-8", newline="\n")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
