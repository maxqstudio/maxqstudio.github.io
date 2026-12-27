#!/usr/bin/env python3
"""Daily Pretio Product Highlights crawler runner (fault-isolated, dual v1 + v2)."""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

from .adapters import ALL_ADAPTERS, DISABLED_ADAPTERS
from .builder import apply_crawler_results, validate_live_v2
from .models import AdapterResult


def _country_today(root: Path, cc: str, override: date | None) -> date:
    public_tools = str((root / "tooling/pretio_public_content").resolve())
    if public_tools not in sys.path:
        sys.path.insert(0, public_tools)
    import validate as v1_val  # type: ignore

    return v1_val.country_today(cc, override)


def run_adapters(
    root: Path,
    *,
    countries: set[str] | None = None,
    as_of: date | None = None,
) -> list[AdapterResult]:
    results: list[AdapterResult] = []
    for adapter in ALL_ADAPTERS:
        if countries and adapter.country not in countries:
            continue
        t0 = time.monotonic()
        today = _country_today(root, adapter.country, as_of)
        try:
            offers = adapter.fetch(root, today)
            status = "ok" if offers else "empty"
            results.append(
                AdapterResult(
                    adapter_name=adapter.name,
                    country=adapter.country,
                    catalog_id=adapter.catalog_id,
                    retailer=adapter.retailer,
                    status=status,
                    offers=offers,
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )
            )
        except Exception as exc:  # noqa: BLE001 — isolate per-adapter failures
            results.append(
                AdapterResult(
                    adapter_name=adapter.name,
                    country=adapter.country,
                    catalog_id=adapter.catalog_id,
                    retailer=adapter.retailer,
                    status="error",
                    offers=[],
                    error=f"{type(exc).__name__}: {exc}",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )
            )
    return results


def render_markdown_summary(
    results: list[AdapterResult], build_report: dict
) -> str:
    lines = [
        "## Pretio Daily Product Highlights Sync",
        "",
        f"- **Generated at:** `{build_report['generated_at']}`",
        f"- **Mode:** `{'dry-run' if build_report['dry_run'] else 'write'}`",
        "",
        "### Adapters",
        "| Adapter | Country | Retailer | Status | Offers | Time | Note |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for r in results:
        note = r.error or ""
        lines.append(
            f"| `{r.adapter_name}` | `{r.country}` | {r.retailer} | `{r.status}` | "
            f"{len(r.offers)} | {r.duration_ms} ms | {note} |"
        )
    for name, reason in sorted(DISABLED_ADAPTERS.items()):
        lines.append(f"| `{name}` | | | `disabled` | 0 | | {reason} |")

    lines.extend(
        [
            "",
            "### Feed Changes (v1 — Legacy National)",
            "| Country | Before | After | Expired Removed | Changed |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for cc, info in build_report["v1"].items():
        lines.append(
            f"| `{cc}` | {info['before']} | {info['after']} | "
            f"{info['expired_removed']} | {'yes' if info['changed'] else 'no'} |"
        )

    if build_report["v2"]:
        lines.extend(
            [
                "",
                "### Feed Changes (v2 — Location-Aware National + Regional)",
                "| Country | Before | After | Expired Removed | Changed |",
                "|---|---:|---:|---:|---|",
            ]
        )
        for cc, info in build_report["v2"].items():
            lines.append(
                f"| `{cc}` | {info['before']} | {info['after']} | "
                f"{info['expired_removed']} | {'yes' if info['changed'] else 'no'} |"
            )
    if build_report.get("global_only"):
        lines.extend(["", "### Feed Changes (global-only markets)", "| Country | Before | After | Expired Removed | Changed |",
                      "|---|---:|---:|---:|---|"])
        for cc, info in build_report["global_only"].items():
            lines.append(f"| `{cc}` | {info['before']} | {info['after']} | {info['expired_removed']} | {'yes' if info['changed'] else 'no'} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Repository root",
    )
    parser.add_argument(
        "--countries",
        type=str,
        default="",
        help="Comma-separated country codes to crawl (default: all configured adapters)",
    )
    parser.add_argument("--as-of", type=date.fromisoformat, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate-v2-only", action="store_true")
    parser.add_argument("--validate-global-only", action="store_true")
    parser.add_argument("--require-legacy-mirror", action="store_true",
                        help="Also check v1/v2 mirror consistency in global publication CI")
    parser.add_argument(
        "--prune-only",
        action="store_true",
        help="Run no adapters; only drop expired items from v1 + v2 feeds and rebuild indexes",
    )
    parser.add_argument("--summary-md", type=Path, default=None)
    args = parser.parse_args()

    if args.require_legacy_mirror and not args.validate_global_only:
        parser.error("--require-legacy-mirror requires --validate-global-only")

    if args.validate_global_only:
        from .builder import _import_validators
        from .global_mirror import LEGACY_ZONE_DATA, validate_legacy_mirror_consistency
        _import_validators(args.root)
        from validate_global_highlights import load_zone_table, validate_live_global
        path = args.root / "pretio/promos/highlights/global/index.json"
        if path.exists():
            report = validate_live_global(args.root, load_zone_table(Path(LEGACY_ZONE_DATA)), args.as_of)
            if args.require_legacy_mirror:
                validate_legacy_mirror_consistency(args.root, args.as_of)
            print(json.dumps({"status": "VALID_GLOBAL", "countries": len(report["countries"])}, indent=2))
        else:
            print(json.dumps({"status": "GLOBAL_NOT_ENABLED"}))
        return 0

    if args.validate_v2_only:
        report = validate_live_v2(args.root, as_of=args.as_of)
        print(json.dumps(report, indent=2))
        return 0

    if args.prune_only:
        build_report = apply_crawler_results(
            args.root, [], as_of=args.as_of, dry_run=args.dry_run
        )
        print(json.dumps(build_report, indent=2))
        return 0

    countries = (
        {c.strip().upper() for c in args.countries.split(",") if c.strip()}
        if args.countries
        else None
    )
    results = run_adapters(args.root, countries=countries, as_of=args.as_of)
    build_report = apply_crawler_results(
        args.root, results, as_of=args.as_of, dry_run=args.dry_run
    )
    md = render_markdown_summary(results, build_report)
    if args.summary_md:
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        args.summary_md.write_text(md, encoding="utf-8", newline="\n")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
