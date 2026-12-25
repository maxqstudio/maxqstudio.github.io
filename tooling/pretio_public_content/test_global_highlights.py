import copy
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from validate import Invalid, observation_expired
from validate_global_highlights import (
    BASE, build_candidate_index, canonical_markets, load_global_currency,
    market_date, validate_candidate,
)

ROOT = Path(__file__).resolve().parents[2]
AS_OF = date(2026, 12, 23)
ZONES = {"MY": {"Asia/Kuala_Lumpur", "Asia/Kuching"}, "DE": {"Europe/Berlin"}, "NL": {"Europe/Amsterdam"}}


class GlobalHighlightContract(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.candidate = Path(self.directory.name)
        catalog = json.loads((ROOT / "pretio/promos/catalog_app.json").read_text(encoding="utf-8"))
        self.catalog = next(row for row in catalog["items"] if row["id"] == "giant-my-promotions")
        self.feed = {
            "schema": "pretio.product_highlights.v2", "schema_version": 2,
            "country": "MY", "currency": "MYR", "revision": "synthetic-test",
            "generated_at": "2026-12-23T00:00:00Z",
            "items": [{
                "id": "fixture-only", "catalog_id": self.catalog["id"],
                "retailer": "Giant", "product_name": "Synthetic fixture, not a real offer",
                "normal_price": "10.00", "promo_price": "8.00", "currency": "MYR",
                "image_url": "https://www.giant.com.my/synthetic-test-only.png",
                "source_url": self.catalog["url"], "observed_at": "2026-12-23T00:00:00Z",
                "valid_from": "2026-12-23", "valid_until": "2026-12-24",
                "locations": [copy.deepcopy(self.catalog["locations"][0])],
            }],
        }

    def write(self, feed=None):
        (self.candidate / "MY.json").write_text(json.dumps(feed or self.feed), encoding="utf-8")

    def build(self, zone="Asia/Kuching"):
        return build_candidate_index(ROOT, self.candidate, {"MY": zone}, ZONES, AS_OF)

    def test_new_market_index_matches_android_contract(self):
        self.write()
        index = self.build()
        self.assertEqual(index["schema"], "pretio.product_highlights.index.v4")
        self.assertEqual(index["schema_version"], 4)
        self.assertEqual(index["countries"][0]["url"], BASE + "/MY.json")
        self.assertEqual(index["countries"][0]["timezone"], "Asia/Kuching")
        self.assertEqual(validate_candidate(ROOT, self.candidate, ZONES, AS_OF), index)

    def test_slim_tzdb_incompatible_alias_rejected(self):
        self.write()
        with self.assertRaisesRegex(Invalid, "slim tzdb"):
            self.build("Asia/Kuala_Lumpur")
        with self.assertRaisesRegex(Invalid, "slim tzdb"):
            market_date("NL", "Europe/Amsterdam", ZONES)

    def test_market_date_and_wrong_country_timezone(self):
        now = datetime(2026, 12, 23, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(market_date("MY", "Asia/Kuching", ZONES, now=now), date(2026, 12, 24))
        self.write()
        with self.assertRaises(Invalid):
            self.build("Europe/Berlin")

    def test_missing_currency_and_wrong_currency_rejected(self):
        self.feed["currency"] = "USD"
        self.write()
        with self.assertRaises(Invalid):
            self.build()

    def test_reject_scope_broader_than_catalog(self):
        self.feed["items"][0]["locations"] = [{"type": "country", "country_code": "MY", "country": "Malaysia"}]
        self.write()
        with self.assertRaises(Invalid):
            self.build()

    def test_payload_tamper_rejected(self):
        self.write()
        self.build()
        with (self.candidate / "MY.json").open("a", encoding="utf-8") as stream:
            stream.write("\n")
        with self.assertRaises(Invalid):
            validate_candidate(ROOT, self.candidate, ZONES, AS_OF)

    def test_index_duplicate_rejected(self):
        self.write()
        index = self.build()
        index["countries"].append(copy.deepcopy(index["countries"][0]))
        (self.candidate / "index.json").write_text(json.dumps(index), encoding="utf-8")
        with self.assertRaises(Invalid):
            validate_candidate(ROOT, self.candidate, ZONES, AS_OF)

    def test_legacy_path_rejected(self):
        self.write()
        index = self.build()
        index["countries"][0]["url"] = "https://maxqstudio.dev/pretio/promos/highlights/v2/MY.json"
        (self.candidate / "index.json").write_text(json.dumps(index), encoding="utf-8")
        with self.assertRaises(Invalid):
            validate_candidate(ROOT, self.candidate, ZONES, AS_OF)

    def test_current_undated_global_offer_accepted_and_expired_rejected(self):
        item = self.feed["items"][0]
        item.pop("valid_until")
        item["observed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.write()
        self.build()
        (self.candidate / "index.json").unlink()
        item["observed_at"] = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.write()
        with self.assertRaisesRegex(Invalid, "expired"):
            self.build()

    def test_observation_boundary_and_legacy_compatibility(self):
        item = {"id": "obs24-fixture", "observed_at": "2026-12-23T00:00:00Z"}
        now = datetime(2026, 12, 24, 0, tzinfo=timezone.utc)
        self.assertFalse(observation_expired(item, "ID", now - timedelta(seconds=1)))
        self.assertTrue(observation_expired(item, "ID", now))
        self.assertFalse(observation_expired({**item, "id": "old-legacy"}, "ID", now))
        self.assertTrue(observation_expired({**item, "id": "new-global"}, "MY", now))
        self.assertFalse(observation_expired({**item, "valid_until": "2026-12-31"}, "MY", now))
        with self.assertRaisesRegex(Invalid, "future observation"):
            observation_expired(item, "MY", now - timedelta(hours=25))

    def test_currency_all_active_markets(self):
        markets = load_global_currency(ROOT, canonical_markets(ROOT))
        self.assertEqual(markets["MY"], "MYR")
        self.assertEqual(markets["NA"], "NAD")
        self.assertNotIn("AQ", markets)


if __name__ == "__main__":
    unittest.main()
