#!/usr/bin/env python3
"""Validate or build a staged global v4 index; never publish public files."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from validate import Invalid, load_catalog, read, require, strict_keys
from validate_location_highlights import (
    _candidate_path, _client_text, _revision, validate_feed,
)

SCHEMA = "pretio.product_highlights.index.v4"
CURRENCY_SCHEMA = "pretio.currency.v2"
BASE = "https://maxqstudio.dev/pretio/promos/highlights/global"
MAX_BYTES = 900 * 1024
INDEX_FIELDS = {"schema", "schema_version", "revision", "countries"}
ENTRY_FIELDS = {"code", "document_id", "url", "revision", "sha256", "timezone"}
CURRENCY_FIELDS = {"code", "name", "symbol", "default_decimal_digits", "symbol_position", "countries"}
CLIENT_SLIM_TIMEZONES_PATH = Path(__file__).with_name("client_slim_timezones.txt")


def load_client_slim_timezones(path=CLIENT_SLIM_TIMEZONES_PATH):
    """Load the 341 canonical IANA zones bundled in Pretio 1.5.8/1.5.9 slim tzdb."""
    zones = {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    require(bool(zones), "empty client slim timezone allowlist")
    return frozenset(zones)


CLIENT_SLIM_TIMEZONES = load_client_slim_timezones()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _payload(path):
    require(path.is_file() and not path.is_symlink(), f"{path.name}: invalid file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(0 < len(raw) <= MAX_BYTES and not raw.startswith(b"\xef\xbb\xbf"),
            f"{path.name}: invalid payload size or BOM")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object), hashlib.sha256(raw).hexdigest()


def canonical_markets(root):
    doc = read(root / "pretio/location/v2/index.json")
    require(doc.get("schema") == "pretio.location.index.v2" and doc.get("schema_version") == 2,
            "invalid canonical location directory")
    codes = [row["code"] for row in doc["countries"]]
    require(0 < len(codes) <= 249 and len(codes) == len(set(codes)) and
            all(re.fullmatch(r"[A-Z]{2}", cc) for cc in codes), "invalid canonical countries")
    return set(codes)


def load_global_currency(root, canonical):
    doc, _ = _payload(root / "pretio/data/currency-global.json")
    strict_keys(doc, {"schema", "schema_version", "revision", "currencies"}, set(), "currency")
    require(doc["schema"] == CURRENCY_SCHEMA and doc["schema_version"] == 2, "invalid global currency schema")
    _revision(doc["revision"], "currency")
    rows = doc["currencies"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 200, "invalid currency count")
    seen, markets = set(), {}
    for row in rows:
        strict_keys(row, CURRENCY_FIELDS, set(), "currency row")
        code = row["code"]
        require(isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code) and code not in seen,
                "invalid or duplicate currency")
        seen.add(code)
        _client_text(row["name"], 64, code)
        _client_text(row["symbol"], 12, code)
        digits = row["default_decimal_digits"]
        require(type(digits) is int and 0 <= digits <= 9 and row["symbol_position"] in ("before", "after"),
                f"{code}: invalid display metadata")
        countries = row["countries"]
        require(isinstance(countries, list) and 1 <= len(countries) <= 249, f"{code}: invalid country list")
        for cc in countries:
            require(isinstance(cc, str) and cc in canonical and cc not in markets,
                    f"{code}: invalid or duplicate market")
            markets[cc] = code
    return markets


def load_zone_table(path):
    """Read an authoritative IANA zone.tab or zone1970.tab supplied by operator."""
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        row = line.split("\t")
        require(len(row) >= 3, "malformed IANA zone table")
        for code in row[0].split(","):
            require(re.fullmatch(r"[A-Z]{2}", code) is not None, "invalid IANA country")
            result.setdefault(code, set()).add(row[2])
    require(bool(result), "empty IANA zone table")
    return result


def market_date(cc, zone, zones, as_of=None, now=None):
    _client_text(zone, 64, f"{cc}.timezone")
    require(zone in zones.get(cc, set()), f"{cc}: timezone not associated with market")
    require(
        zone in CLIENT_SLIM_TIMEZONES,
        f"{cc}: timezone '{zone}' unsupported by Pretio 1.5.8/1.5.9 slim tzdb",
    )
    try:
        tz = ZoneInfo(zone)
    except ZoneInfoNotFoundError as exc:
        raise Invalid(f"{cc}: unknown IANA timezone") from exc
    return as_of if as_of else (now or datetime.now(timezone.utc)).astimezone(tz).date()


def _catalog_contains_scope(catalog_rule, offer_rule):
    if catalog_rule["country_code"] != offer_rule["country_code"]:
        return False
    if catalog_rule["type"] == "country":
        return True
    if offer_rule["type"] == "country":
        return False
    if catalog_rule["type"] == "province":
        return bool(catalog_rule.get("province_code")) and catalog_rule["province_code"] == offer_rule.get("province_code")
    return (catalog_rule["type"] == offer_rule["type"] == "city" and
            bool(catalog_rule.get("city_code")) and catalog_rule["city_code"] == offer_rule.get("city_code") and
            catalog_rule.get("province_code") == offer_rule.get("province_code"))


def _bindings(root, candidate, timezone_by_country, zones, as_of=None):
    canonical = canonical_markets(root)
    currency = load_global_currency(root, canonical)
    _, catalogs = load_catalog(root)
    paths = sorted(p for p in candidate.glob("*.json") if p.name != "index.json")
    require(len(paths) <= len(canonical), "too many countries")
    require(set(timezone_by_country) == {p.stem for p in paths}, "missing or extra timezone mapping")
    entries = []
    for path in paths:
        cc = path.stem
        require(cc in canonical, "unknown country feed filename")
        day = market_date(cc, timezone_by_country[cc], zones, as_of)
        data, sha = _payload(path)
        feed = validate_feed(root, data, cc, catalogs, currency, day)
        for item in feed["items"]:
            catalog = catalogs[item["catalog_id"]]
            require(all(any(_catalog_contains_scope(rule, offer) for rule in catalog["locations"])
                        for offer in item["locations"]),
                    f"{cc}/{item['id']}: offer scope exceeds catalog scope")
        entries.append({"code": cc, "document_id": cc, "url": f"{BASE}/{cc}.json",
                        "revision": feed["revision"], "sha256": sha, "timezone": timezone_by_country[cc]})
    return entries


def _validate_index(root, candidate, zones, as_of=None):
    index, _ = _payload(candidate / "index.json")
    strict_keys(index, INDEX_FIELDS, set(), "global index")
    require(index["schema"] == SCHEMA and index["schema_version"] == 4, "invalid global index schema")
    _revision(index["revision"], "global index")
    entries = index["countries"]
    require(isinstance(entries, list) and len(entries) <= 249, "invalid global index entries")
    mappings = {}
    for entry in entries:
        strict_keys(entry, ENTRY_FIELDS, set(), "global index row")
        cc = entry["code"]
        require(isinstance(cc, str) and re.fullmatch(r"[A-Z]{2}", cc) and cc not in mappings,
                "invalid or duplicate market code")
        mappings[cc] = entry["timezone"]
    require(entries == _bindings(root, candidate, mappings, zones, as_of),
            "invalid global index binding/hash/revision or extra feed")
    return index


def validate_candidate(root, candidate, zones, as_of=None):
    return _validate_index(root, _candidate_path(root, candidate), zones, as_of)


def validate_live_global(root, zones, as_of=None):
    directory = root / "pretio/promos/highlights/global"
    require(directory.is_dir() and not directory.is_symlink(), "global publication directory missing or invalid")
    return _validate_index(root, directory, zones, as_of)


def build_candidate_index(root, candidate, timezone_by_country, zones, as_of=None):
    candidate = _candidate_path(root, candidate)
    path = candidate / "index.json"
    require(not path.exists() and not path.is_symlink(), "index already exists")
    index = {"schema": SCHEMA, "schema_version": 4,
             "revision": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "countries": _bindings(root, candidate, timezone_by_country, zones, as_of)}
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    return validate_candidate(root, candidate, zones, as_of)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--zone-tab", type=Path, required=True)
    parser.add_argument("--timezones", type=Path, help="JSON code-to-IANA-zone map; build only")
    parser.add_argument("--as-of", type=date.fromisoformat)
    args = parser.parse_args()
    try:
        zones = load_zone_table(args.zone_tab)
        index = (build_candidate_index(args.root, args.candidate, read(args.timezones), zones, args.as_of)
                 if args.timezones else validate_candidate(args.root, args.candidate, zones, args.as_of))
        print(json.dumps({"status": "VALIDATED_GLOBAL_CANDIDATE_ONLY", **index}, indent=2))
    except (Invalid, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"VALIDATION_FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
