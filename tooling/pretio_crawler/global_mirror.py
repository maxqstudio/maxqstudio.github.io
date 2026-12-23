"""Keep the global reader's legacy-market mirror in sync with validated feeds."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from .builder import _import_validators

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


def sync_legacy_mirror(root, *, as_of=None, initialize=False, zone_tab=Path(LEGACY_ZONE_DATA)):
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
    for cc in source:
        zone_map.setdefault(cc, v1.TIMEZONE.get(cc))
        if not zone_map[cc]:
            raise ValueError(f"{cc}: explicit IANA timezone required")
    changed = {}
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
        for cc in old_entries.keys() - source.keys():
            path = directory / f"{cc}.json"
            payload, digest = global_val._payload(path)
            if digest != old_entries[cc]["sha256"] or payload["revision"] != old_entries[cc]["revision"]:
                raise ValueError(f"{cc}: existing global-only feed binding mismatch")
            day = global_val.market_date(cc, zone_map[cc], zones, as_of)
            # Global-only manual/adapter records expire even on a legacy-only crawl.
            kept = [row for row in payload["items"] if not (
                row.get("valid_until") and v1.parse_day(row["valid_until"], f"{cc}: valid_until") < day
            )]
            if len(kept) != len(payload["items"]):
                payload["items"] = kept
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
        directory.mkdir(parents=True, exist_ok=True)
        for name, raw in changed.items():
            (directory / name).write_bytes(raw)
    global_val.validate_live_global(root, zones, as_of)
    return {"enabled": True, "changed": bool(changed),
            "countries": {cc: len(doc["items"]) for cc, doc in source.items()}}
