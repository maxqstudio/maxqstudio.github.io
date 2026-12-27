"""Keep the global reader's legacy-market mirror in sync with validated feeds."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from .builder import _import_validators, _cap_items, _items_equivalent

LEGACY_ZONE_DATA = "/usr/share/zoneinfo/zone.tab"


def _encode(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _national_catalog_rule(catalog, country):
    rules = [r for r in catalog["locations"] if r["type"] == "country" and r["country_code"] == country]
    if len(rules) != 1:
        raise ValueError(f"{country}: legacy national offer lacks verified national catalog scope")
    return rules[0]


def legacy_union(root, as_of=None):
    """Build location-aware views of the existing v1/v2 data, never new offers."""
    v1, _ = _import_validators(root)
    from tooling.pretio_crawler.builder import validate_live_v2
    v1.validate(root, as_of=as_of, strict_expiry=True)
    validate_live_v2(root, as_of=as_of)
    _, catalogs = v1.load_catalog(root)
    highlights = root / "pretio/promos/highlights"
    index = json.loads((highlights / "index.json").read_bytes())
    result = {}
    for entry in index["countries"]:
        cc = entry["code"]
        national = json.loads((highlights / f"{cc}.json").read_bytes())
        scoped_path = highlights / "v2" / f"{cc}.json"
        scoped = json.loads(scoped_path.read_bytes()) if scoped_path.exists() else None
        items = {row["id"]: row for row in scoped["items"]} if scoped else {}
        for row in national["items"]:
            if row["id"] in items:
                existing = items[row["id"]]
                if ([loc["type"] for loc in existing["locations"]] != ["country"] or
                        any(existing.get(key) != row.get(key) for key in (
                            "catalog_id", "currency", "normal_price", "promo_price", "valid_from", "valid_until"
                        ))):
                    raise ValueError(f"{cc}/{row['id']}: inconsistent overlapping legacy offers")
            else:
                items[row["id"]] = {**row, "locations": [_national_catalog_rule(catalogs[row["catalog_id"]], cc)]}
        generated = max(national["generated_at"], scoped["generated_at"]) if scoped else national["generated_at"]
        result[cc] = {
            "schema": "pretio.product_highlights.v2", "schema_version": 2,
            "country": cc, "currency": national["currency"],
            "revision": "", "generated_at": generated, "items": list(items.values()),
        }
    return result



def validate_legacy_mirror_consistency(root, as_of=None):
    """Reject global legacy-market offers that a subsequent sync would overwrite.

    The global file is a projection of v1/v2 for these markets, not an independent
    source. Compare full items including observation timestamps and location rules.
    This check is for publication CI, not the watcher's expiration/pruning trigger.
    """
    source = legacy_union(root, as_of)
    directory = root / "pretio/promos/highlights/global"
    for cc, expected in source.items():
        path = directory / f"{cc}.json"
        if not path.is_file():
            raise ValueError(f"{cc}: global legacy mirror missing")
        actual = json.loads(path.read_bytes())
        if actual["items"] != expected["items"]:
            raise ValueError(
                f"{cc}: global legacy mirror differs from v1/v2; "
                "publish national offers in v1/v2 and regional offers in v2 first"
            )
    return len(source)


def sync_legacy_mirror(root, *, as_of=None, initialize=False, zone_tab=Path(LEGACY_ZONE_DATA), results=(), dry_run=False):
    """Stage, verify, then replace only changed global mirror bytes. No legacy edits."""
    v1, _ = _import_validators(root)
    import validate_global_highlights as global_val
    from validate_location_highlights import _read_client_payload

    directory = root / "pretio/promos/highlights/global"
    index_path = directory / "index.json"
    if not index_path.exists() and not initialize:
        return {"enabled": False, "changed": False, "countries": {}}
    source = legacy_union(root, as_of)
    zones = global_val.load_zone_table(zone_tab)
    old_index = json.loads(index_path.read_bytes()) if index_path.exists() else None
    old_entries = {row["code"]: row for row in old_index["countries"]} if old_index else {}
    zone_map = {cc: row["timezone"] for cc, row in old_entries.items()}
    for result in results:
        if result.status == "ok" and result.country not in source and result.country not in old_entries:
            result.status, result.error = "error", "global market requires an existing verified index entry"
    for cc in source:
        zone_map.setdefault(cc, v1.TIMEZONE.get(cc))
        if not zone_map[cc]:
            raise ValueError(f"{cc}: explicit IANA timezone required")
    changed = {}
    changes = {}
    _, catalogs = v1.load_catalog(root)
    currencies = global_val.load_global_currency(root, global_val.canonical_markets(root))
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    with tempfile.TemporaryDirectory(prefix="pretio-global-") as temp:
        staged = Path(temp)
        for cc, doc in source.items():
            path = directory / f"{cc}.json"
            if path.is_file():
                old, _ = _read_client_payload(path)
                if {k: v for k, v in old.items() if k != "revision"} == {k: v for k, v in doc.items() if k != "revision"}:
                    (staged / path.name).write_bytes(path.read_bytes())
                    continue
            doc["revision"] = f"pretio-global-{cc}-" + hashlib.sha256(_encode(doc)).hexdigest()[:24]
            raw = _encode(doc)
            (staged / f"{cc}.json").write_bytes(raw)
            changed[f"{cc}.json"] = raw
        # Independently published nonlegacy markets are retained exactly, not mirrored.
        for cc in sorted(old_entries.keys() - source.keys()):
            path = directory / f"{cc}.json"
            payload, digest = global_val._payload(path)
            if digest != old_entries[cc]["sha256"] or payload["revision"] != old_entries[cc]["revision"]:
                raise ValueError(f"{cc}: existing global-only feed binding mismatch")
            day = global_val.market_date(cc, zone_map[cc], zones, as_of)
            # Global-only manual/adapter records expire even on a legacy-only crawl.
            old_items = list(payload["items"])
            kept = [row for row in old_items if not v1.offer_expired(row, cc, day)]
            expired_removed = len(old_items) - len(kept)
            for result in results:
                if result.country != cc or result.status != "ok" or not result.offers:
                    continue
                key = (result.retailer, result.catalog_id)
                incoming = [offer.to_v2_dict() for offer in result.offers
                            if offer.country == cc and (offer.retailer, offer.catalog_id) == key]
                if not incoming or len(incoming) != len(result.offers):
                    result.status, result.error = "error", "global adapter scope mismatch"
                    continue
                try:
                    candidate = {**payload, "items": incoming}
                    global_val.validate_feed(root, candidate, cc, catalogs, currencies, day)
                    for item in incoming:
                        catalog = catalogs[item["catalog_id"]]
                        if not all(any(global_val._catalog_contains_scope(rule, offer)
                                       for rule in catalog["locations"]) for offer in item["locations"]):
                            raise ValueError("global adapter offer exceeds catalog scope")
                    other = [row for row in kept if (row["retailer"], row["catalog_id"]) != key]
                    merged = _cap_items(other + incoming)
                    if any(row not in merged for row in other):
                        raise ValueError("global adapter would displace unrelated offers")
                    global_val.validate_feed(root, {**payload, "items": merged}, cc, catalogs, currencies, day)
                    if len(merged) * 2 < len(kept):
                        raise ValueError("global adapter would remove more than half of active country items")
                except (ValueError, KeyError, TypeError, global_val.Invalid) as exc:
                    result.status, result.error = "error", f"global adapter rejected: {exc}"
                    continue
                kept = merged
            dirty = not _items_equivalent(old_items, kept)
            changes[cc] = {"before": len(old_items), "after": len(kept),
                           "expired_removed": expired_removed, "changed": dirty}
            if dirty:
                payload["items"] = kept
                payload["generated_at"] = now
                payload["revision"] = f"pretio-global-{cc}-" + hashlib.sha256(_encode({k: v for k, v in payload.items() if k != "revision"})).hexdigest()[:24]
                raw = _encode(payload)
                changed[path.name] = raw
            else:
                raw = path.read_bytes()
            (staged / path.name).write_bytes(raw)
        index = global_val.build_candidate_index(root, staged, zone_map, zones, as_of)
        if old_index and old_index["countries"] == index["countries"]:
            # Unchanged feed bytes must not churn index revision.
            index["revision"] = old_index["revision"]
        else:
            index["revision"] = "pretio-global-index-" + hashlib.sha256(_encode(index["countries"])).hexdigest()[:24]
        index_raw = _encode(index)
        if not index_path.is_file() or index_path.read_bytes() != index_raw:
            changed["index.json"] = index_raw
        # Candidate validated all countries, currency, scope, price, expiry and bindings.
        # Data before index, with the entire set committed as one PR.
        if not dry_run:
            directory.mkdir(parents=True, exist_ok=True)
            for name, raw in changed.items():
                (directory / name).write_bytes(raw)
    if not dry_run:
        global_val.validate_live_global(root, zones, as_of)
    return {"enabled": True, "changed": bool(changed),
            "countries": {cc: len(doc["items"]) for cc, doc in source.items()}, "global_only": changes}
