"""Offline migration verification; never writes the actual public tree."""
import hashlib
import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from tooling.pretio_crawler.global_mirror import legacy_union, sync_legacy_mirror
from tooling.pretio_crawler import watcher

ROOT = Path(__file__).resolve().parents[2]
ZONE_TAB = Path("/usr/share/zoneinfo/zone.tab")


@unittest.skipUnless(ZONE_TAB.is_file(), "IANA tzdata required for global publisher")
class GlobalMirrorTest(unittest.TestCase):
    def setUp(self):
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

    def test_watcher_allows_only_global_feed_json(self):
        self.assertTrue(watcher.file_allowed("daily", "pretio/promos/highlights/global/MY.json"))
        self.assertTrue(watcher.file_allowed("prune", "pretio/promos/highlights/global/index.json"))
        self.assertFalse(watcher.file_allowed("daily", "pretio/promos/highlights/global/audit.json"))
        self.assertFalse(watcher.file_allowed("daily", "pretio/data/currency-global.json"))


if __name__ == "__main__":
    unittest.main()
