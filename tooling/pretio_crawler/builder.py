"""Dual-feed (v1 + v2) deterministic builder and strict live validator."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .models import AdapterResult, CrawledOffer

V2_URL_BASE = "https://maxqstudio.dev/pretio/promos/highlights/v2"
V2_FEED_SCHEMA = "pretio.product_highlights.v2"
V2_INDEX_SCHEMA = "pretio.product_highlights.index.v3"
MAX_PER_RETAILER = 20
MAX_PER_COUNTRY = 80


def _import_validators(root: Path):
    public_tools = str((root / "tooling/pretio_public_content").resolve())
    if public_tools not in sys.path:
        sys.path.insert(0, public_tools)
    import validate as v1_val  # type: ignore
    import validate_location_highlights as v2_val  # type: ignore

    return v1_val, v2_val


def _write_json_lf(path: Path, payload: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _is_expired(item: dict[str, Any], cc: str, today: date, v1_val: Any) -> bool:
    return v1_val.offer_expired(item, cc, today)


def _cap_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Reserve one offer from each catalog before filling remaining retailer/country
    # slots. Keep the original order of selected rows, and never exceed either cap.
    selected: set[int] = set()
    seen_ids: set[str] = set()
    seen_catalogs: set[str] = set()
    by_retailer: dict[str, int] = {}

    def take(index: int, item: dict[str, Any]) -> bool:
        item_id, retailer = item["id"], item["retailer"]
        if item_id in seen_ids or len(selected) >= MAX_PER_COUNTRY:
            return False
        if by_retailer.get(retailer, 0) >= MAX_PER_RETAILER:
            return False
        selected.add(index)
        seen_ids.add(item_id)
        by_retailer[retailer] = by_retailer.get(retailer, 0) + 1
        return True

    for index, item in enumerate(items):
        catalog_id = item["catalog_id"]
        if catalog_id not in seen_catalogs and take(index, item):
            seen_catalogs.add(catalog_id)
    for index, item in enumerate(items):
        take(index, item)
    return [item for index, item in enumerate(items) if index in selected]


def _normalize_item_for_compare(item: dict[str, Any]) -> dict[str, Any]:
    """Keep dated and legacy records stable; refresh managed observation timestamps."""
    if not item.get("valid_until") and item.get("id", "").startswith("obs24-"):
        return item
    return {k: v for k, v in item.items() if k != "observed_at"}


def _items_equivalent(old_items: list[dict[str, Any]], new_items: list[dict[str, Any]]) -> bool:
    if len(old_items) != len(new_items):
        return False
    return [
        _normalize_item_for_compare(x) for x in old_items
    ] == [_normalize_item_for_compare(x) for x in new_items]


def validate_live_v2(root: Path, as_of: date | None = None) -> dict[str, Any]:
    """Validate live pretio/promos/highlights/v2/ feeds and index v3 strictly."""
    v1_val, v2_val = _import_validators(root)
    v2_dir = root / "pretio/promos/highlights/v2"
    index_path = v2_dir / "index.json"
    v1_val.require(index_path.is_file(), "v2: index.json missing")
    _, catalogs = v1_val.load_catalog(root)
    currencies = v1_val.load_currency(root)

    index_payload = json.loads(index_path.read_bytes().decode("utf-8"))
    index = v1_val.strict_keys(index_payload, v1_val.INDEX_TOP, set(), "v2.index")
    v1_val.require(
        index["schema"] == V2_INDEX_SCHEMA and index["schema_version"] == 3,
        "v2.index: incompatible schema",
    )
    v1_val.require(isinstance(index["countries"], list) and bool(index["countries"]), "v2.index: countries required")

    paths = sorted(p for p in v2_dir.glob("*.json") if p.name != "index.json")
    expected_entries: list[dict[str, Any]] = []
    counts: dict[str, dict[str, Any]] = {}
    for path in paths:
        cc = path.stem
        raw_bytes = path.read_bytes()
        v1_val.require(len(raw_bytes) <= 900 * 1024, f"v2/{path.name}: exceeds 900 KiB limit")
        payload = json.loads(raw_bytes.decode("utf-8"))
        feed = v2_val.validate_feed(root, payload, cc, catalogs, currencies, as_of)
        sha = hashlib.sha256(raw_bytes).hexdigest()
        expected_entries.append(
            {
                "code": cc,
                "document_id": cc,
                "revision": feed["revision"],
                "sha256": sha,
                "url": f"{V2_URL_BASE}/{cc}.json",
            }
        )
        counts[cc] = {"items": len(feed["items"]), "currency": feed["currency"]}

    v1_val.require(
        index["countries"] == expected_entries,
        "v2.index: country/hash/revision binding mismatch",
    )
    return {"status": "VALID_V2", "countries": counts}


def apply_crawler_results(
    root: Path,
    results: list[AdapterResult],
    *,
    as_of: date | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Merge adapter results into v1 and v2 feeds with strict validation and fault isolation."""
    v1_val, v2_val = _import_validators(root)
    _, catalogs = v1_val.load_catalog(root)
    currencies = v1_val.load_currency(root)

    now = datetime.now(timezone.utc).replace(microsecond=0)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    utc = now.isoformat().replace("+00:00", "Z")

    # Group successful offers by country and exact retailer/catalog pair.
    v1_new_by_country: dict[str, dict[tuple[str, str], list[dict[str, Any]]]] = {}
    v2_new_by_country: dict[str, dict[tuple[str, str], list[dict[str, Any]]]] = {}
    for res in results:
        if res.status != "ok" or not res.offers:
            continue
        cc = res.country
        today = v1_val.country_today(cc, as_of)
        currency = currencies.get(cc)
        if not currency:
            continue

        valid_v1: list[dict[str, Any]] = []
        valid_v2: list[dict[str, Any]] = []
        for offer in res.offers:
            if offer.catalog_id != res.catalog_id or offer.retailer != res.retailer:
                continue
            v1_item = offer.to_v1_dict()
            try:
                is_exp = v1_val.validate_highlight_item(
                    v1_item, f"{res.adapter_name}.{offer.id}", cc, currency, catalogs, today
                )
            except Exception:
                continue
            if is_exp:
                continue
            valid_v2.append(offer.to_v2_dict())
            if offer.is_countrywide:
                valid_v1.append(v1_item)

        if valid_v1:
            v1_new_by_country.setdefault(cc, {}).setdefault((res.retailer, res.catalog_id), []).extend(valid_v1)
        if valid_v2:
            v2_new_by_country.setdefault(cc, {}).setdefault((res.retailer, res.catalog_id), []).extend(valid_v2)

    # --- 1. Update v1 feeds (pretio/promos/highlights/<CC>.json + index.json) ---
    v1_index_path = root / "pretio/promos/highlights/index.json"
    v1_index = json.loads(v1_index_path.read_bytes().decode("utf-8"))
    v1_changes: dict[str, dict[str, Any]] = {}
    v1_index_dirty = False

    for entry in v1_index["countries"]:
        cc = entry["code"]
        feed_path = root / f"pretio/promos/highlights/{cc}.json"
        feed = json.loads(feed_path.read_bytes().decode("utf-8"))
        today = v1_val.country_today(cc, as_of)

        old_items: list[dict[str, Any]] = list(feed.get("items", []))
        fresh_catalogs = v1_new_by_country.get(cc, {})

        # Keep existing non-expired items from catalogs NOT replaced in this run.
        kept: list[dict[str, Any]] = []
        expired_removed = 0
        for item in old_items:
            if _is_expired(item, cc, today, v1_val):
                expired_removed += 1
                continue
            if (item.get("retailer"), item.get("catalog_id")) in fresh_catalogs:
                continue
            kept.append(item)

        merged_items: list[dict[str, Any]] = []
        for key in sorted(fresh_catalogs):
            merged_items.extend(fresh_catalogs[key])
        merged_items.extend(kept)
        merged_items = _cap_items(merged_items)

        changed = not _items_equivalent(old_items, merged_items)
        if changed:
            feed["items"] = merged_items
            feed["generated_at"] = utc
            feed["revision"] = f"pretio-highlights-{cc}-{stamp}"
            if not dry_run:
                sha = _write_json_lf(feed_path, feed)
                entry["revision"] = feed["revision"]
                entry["sha256"] = sha
            v1_index_dirty = True
        v1_changes[cc] = {
            "before": len(old_items),
            "after": len(merged_items),
            "expired_removed": expired_removed,
            "changed": changed,
        }

    if v1_index_dirty and not dry_run:
        v1_index["revision"] = utc
        _write_json_lf(v1_index_path, v1_index)

    # --- 2. Update v2 location-aware feeds (pretio/promos/highlights/v2/) ---
    v2_dir = root / "pretio/promos/highlights/v2"
    v2_index_path = v2_dir / "index.json"
    existing_v2_countries: set[str] = set()
    if v2_dir.is_dir():
        for p in v2_dir.glob("*.json"):
            if p.name != "index.json":
                existing_v2_countries.add(p.stem)

    v2_countries = sorted(existing_v2_countries | set(v2_new_by_country.keys()))
    v2_changes: dict[str, dict[str, Any]] = {}
    v2_index_entries: list[dict[str, Any]] = []
    v2_any_changed = not v2_index_path.is_file()

    for cc in v2_countries:
        feed_path = v2_dir / f"{cc}.json"
        today = v1_val.country_today(cc, as_of)
        currency = currencies[cc]
        if feed_path.is_file():
            existing_feed = json.loads(feed_path.read_bytes().decode("utf-8"))
            old_items = list(existing_feed.get("items", []))
            old_revision = existing_feed.get("revision") or f"pretio-highlights-v2-{cc}-{stamp}"
        else:
            existing_feed = None
            old_items = []
            old_revision = f"pretio-highlights-v2-{cc}-{stamp}"

        fresh_catalogs = v2_new_by_country.get(cc, {})
        kept: list[dict[str, Any]] = []
        expired_removed = 0
        for item in old_items:
            if _is_expired(item, cc, today, v1_val):
                expired_removed += 1
                continue
            if (item.get("retailer"), item.get("catalog_id")) in fresh_catalogs:
                continue
            kept.append(item)

        merged_items = []
        for key in sorted(fresh_catalogs):
            merged_items.extend(fresh_catalogs[key])
        merged_items.extend(kept)
        merged_items = _cap_items(merged_items)

        changed = existing_feed is None or not _items_equivalent(old_items, merged_items)
        revision = f"pretio-highlights-v2-{cc}-{stamp}" if changed else old_revision
        feed_doc = {
            "schema": V2_FEED_SCHEMA,
            "schema_version": 2,
            "country": cc,
            "currency": currency,
            "revision": revision,
            "generated_at": utc if changed else existing_feed["generated_at"],
            "items": merged_items,
        }
        # Validate candidate v2 feed strictly BEFORE writing.
        v2_val.validate_feed(root, feed_doc, cc, catalogs, currencies, as_of)

        if changed:
            v2_any_changed = True
            if not dry_run:
                sha = _write_json_lf(feed_path, feed_doc)
            else:
                raw = (json.dumps(feed_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                sha = hashlib.sha256(raw).hexdigest()
        else:
            sha = hashlib.sha256(feed_path.read_bytes()).hexdigest()

        v2_index_entries.append(
            {
                "code": cc,
                "document_id": cc,
                "revision": revision,
                "sha256": sha,
                "url": f"{V2_URL_BASE}/{cc}.json",
            }
        )
        v2_changes[cc] = {
            "before": len(old_items),
            "after": len(merged_items),
            "expired_removed": expired_removed,
            "changed": changed,
        }

    if v2_index_entries and v2_any_changed and not dry_run:
        v2_index = {
            "schema": V2_INDEX_SCHEMA,
            "schema_version": 3,
            "revision": utc,
            "countries": v2_index_entries,
        }
        _write_json_lf(v2_index_path, v2_index)

    global_changes = {}
    # Final strict validation pass on disk when not dry-run.
    if not dry_run:
        v1_val.validate(root, as_of=as_of, strict_expiry=True)
        if v2_index_entries:
            validate_live_v2(root, as_of=as_of)
        from .global_mirror import sync_legacy_mirror
        global_changes = sync_legacy_mirror(root, as_of=as_of, results=results).get("global_only", {})
    elif any(res.country not in currencies for res in results):
        from .global_mirror import sync_legacy_mirror
        global_changes = sync_legacy_mirror(root, as_of=as_of, results=results, dry_run=True).get("global_only", {})

    return {
        "generated_at": utc,
        "dry_run": dry_run,
        "v1": v1_changes,
        "v2": v2_changes,
        "global_only": global_changes,
    }
