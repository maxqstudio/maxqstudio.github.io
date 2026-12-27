"""Offline migration verification; never writes the actual public tree."""
import hashlib
import json
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tooling.pretio_crawler.global_mirror import (
    legacy_union, sync_legacy_mirror, validate_legacy_mirror_consistency,
)
from tooling.pretio_crawler import watcher

ROOT = Path(__file__).resolve().parents[2]
ZONE_TAB = Path("/usr/share/zoneinfo/zone.tab")


@unittest.skipUnless(ZONE_TAB.is_file(), "IANA tzdata required for global publisher")
class GlobalMirrorTest(unittest.TestCase):
    def setUp(self):
        from tooling.pretio_crawler.builder import _import_validators
        _import_validators(ROOT)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for relative in ("pretio/data", "pretio/promos", "pretio/location/v2"):
            shutil.copytree(ROOT / relative, self.root / relative)
        # This is a fresh synthetic deployment, independent of the live global mirror.
        global_path = self.root / "pretio/promos/highlights/global"
        if global_path.exists():
            shutil.rmtree(global_path)
        hits = []
        for path in (self.root / "pretio/promos/highlights").rglob("*.json"):
            doc = json.loads(path.read_bytes())
            hits.extend(date.fromisoformat(x["valid_until"]) for x in doc.get("items", []) if x.get("valid_until"))
        self.as_of = min(hits) if hits else date(2026, 12, 23)

    def legacy_digest(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (self.root / "pretio/promos/highlights").rglob("*.json")
                if "global" not in p.relative_to(self.root).parts}

    def test_before_activation_no_writes(self):
        self.assertFalse(sync_legacy_mirror(self.root, as_of=self.as_of)["enabled"])
        self.assertFalse((self.root / "pretio/promos/highlights/global").exists())

    def test_migration_keeps_union_and_legacy_bytes_then_no_op(self):
        before = self.legacy_digest()
        source = legacy_union(self.root, self.as_of)
        result = sync_legacy_mirror(self.root, as_of=self.as_of, initialize=True)
        self.assertEqual(result["countries"], {cc: len(doc["items"]) for cc, doc in source.items()})
        for cc, doc in source.items():
            actual = json.loads((self.root / "pretio/promos/highlights/global" / f"{cc}.json").read_bytes())
            self.assertEqual(actual["items"], doc["items"])
        self.assertEqual(before, self.legacy_digest())
        self.assertFalse(sync_legacy_mirror(self.root, as_of=self.as_of)["changed"])
        self.assertEqual(before, self.legacy_digest())

    def test_publication_gate_rejects_global_only_legacy_market_offer(self):
        sync_legacy_mirror(self.root, as_of=self.as_of, initialize=True)
        self.assertEqual(validate_legacy_mirror_consistency(self.root, self.as_of), 7)
        directory = self.root / "pretio/promos/highlights/global"
        path = directory / "US.json"
        doc = json.loads(path.read_bytes())
        catalog = next(x for x in json.loads((self.root / "pretio/promos/catalog_app.json").read_bytes())["items"]
                       if x["id"] == "westborn-market-us-michigan")
        doc["items"].append({
            "id": "fixture-unmirrored-us", "catalog_id": catalog["id"], "retailer": catalog["merchant"],
            "product_name": "Synthetic regional fixture", "currency": "USD",
            "normal_price": "10", "promo_price": "8",
            "image_url": "https://westbornmarket.com/fixture.png", "source_url": catalog["url"],
            "observed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "valid_until": (self.as_of + timedelta(days=1)).isoformat(),
            "locations": [catalog["locations"][0]],
        })
        # Rebuild the global index: mere schema/hash validity cannot detect this.
        path.write_text(json.dumps(doc), encoding="utf-8")
        from tooling.pretio_crawler.builder import _import_validators
        _import_validators(self.root)
        from validate_global_highlights import build_candidate_index, load_zone_table, validate_live_global
        index = directory / "index.json"
        zones = {x["code"]: x["timezone"] for x in json.loads(index.read_bytes())["countries"]}
        with tempfile.TemporaryDirectory() as temp:
            staged = Path(temp) / "stage"
            shutil.copytree(directory, staged)
            (staged / "index.json").unlink()
            build_candidate_index(self.root, staged, zones, load_zone_table(ZONE_TAB), self.as_of)
            shutil.copyfile(staged / "index.json", index)
        validate_live_global(self.root, load_zone_table(ZONE_TAB), self.as_of)
        with self.assertRaisesRegex(ValueError, "US: global legacy mirror differs"):
            validate_legacy_mirror_consistency(self.root, self.as_of)

    def test_managed_global_undated_pruned_without_legacy_drop(self):
        sync_legacy_mirror(self.root, as_of=self.as_of, initialize=True)
        directory = self.root / "pretio/promos/highlights/global"
        from tooling.pretio_crawler.builder import _import_validators, _items_equivalent
        _import_validators(self.root)
        from validate_global_highlights import build_candidate_index, load_zone_table
        catalog = next(x for x in json.loads((self.root / "pretio/promos/catalog_app.json").read_bytes())["items"]
                       if x["id"] == "giant-my-promotions")
        now = datetime.now(timezone.utc)
        item = {"id": "obs24-fixture", "catalog_id": catalog["id"], "retailer": "Giant",
                "product_name": "Synthetic fixture only", "currency": "MYR",
                "normal_price": "10", "promo_price": "8",
                "image_url": "https://www.giant.com.my/fixture.png", "source_url": catalog["url"],
                "observed_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "locations": [catalog["locations"][0]]}
        feed = {"schema": "pretio.product_highlights.v2", "schema_version": 2,
                "country": "MY", "currency": "MYR", "revision": "fixture",
                "generated_at": item["observed_at"], "items": [item]}
        index_path = directory / "index.json"
        zones = {x["code"]: x["timezone"] for x in json.loads(index_path.read_bytes())["countries"]}
        zones["MY"] = "Asia/Kuching"
        before = self.legacy_digest()
        (directory / "MY.json").write_text(json.dumps(feed), encoding="utf-8")
        with tempfile.TemporaryDirectory() as temp:
            staged = Path(temp) / "stage"
            shutil.copytree(directory, staged)
            (staged / "index.json").unlink()
            index = build_candidate_index(self.root, staged, zones, load_zone_table(ZONE_TAB), self.as_of)
            shutil.copyfile(staged / "index.json", index_path)
        later = {**item, "observed_at": (now + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        self.assertFalse(_items_equivalent([item], [later]))
        # Simulate clock aging without any live refresh.
        item["observed_at"] = (now - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
        raw = json.dumps(feed).encode()
        (directory / "MY.json").write_bytes(raw)
        next(x for x in index["countries"] if x["code"] == "MY")["sha256"] = hashlib.sha256(raw).hexdigest()
        index_path.write_text(json.dumps(index), encoding="utf-8")
        self.assertTrue(sync_legacy_mirror(self.root, as_of=self.as_of)["changed"])
        self.assertEqual(json.loads((directory / "MY.json").read_bytes())["items"], [])
        self.assertEqual(before, self.legacy_digest())

    def test_watcher_allows_only_global_feed_json(self):
        self.assertTrue(watcher.file_allowed("daily", "pretio/promos/highlights/global/MY.json"))
        self.assertTrue(watcher.file_allowed("prune", "pretio/promos/highlights/global/index.json"))
        self.assertFalse(watcher.file_allowed("daily", "pretio/promos/highlights/global/audit.json"))
        self.assertFalse(watcher.file_allowed("daily", "pretio/data/currency-global.json"))


if __name__ == "__main__":
    unittest.main()
