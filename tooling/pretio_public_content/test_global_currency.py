import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class GlobalCurrencyContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.global_doc = json.loads((ROOT / "pretio/data/currency-global.json").read_text(encoding="utf-8"))
        cls.legacy = json.loads((ROOT / "pretio/data/currency.json").read_text(encoding="utf-8"))
        cls.directory = json.loads((ROOT / "pretio/location/v2/index.json").read_text(encoding="utf-8"))
        cls.catalog = json.loads((ROOT / "pretio/promos/catalog_app.json").read_text(encoding="utf-8"))

    def test_schema_and_country_mappings(self):
        doc = self.global_doc
        self.assertEqual(set(doc), {"schema", "schema_version", "revision", "currencies"})
        self.assertEqual(doc["schema"], "pretio.currency.global.v1")
        self.assertEqual(doc["schema_version"], 1)
        self.assertTrue(0 < len(doc["revision"]) <= 80)
        self.assertTrue(0 < len(doc["currencies"]) <= 200)
        canonical = {row["code"] for row in self.directory["countries"]}
        seen_codes, seen_countries = set(), set()
        for row in doc["currencies"]:
            self.assertEqual(set(row), {"code", "name", "symbol", "default_decimal_digits", "symbol_position", "countries"})
            self.assertRegex(row["code"], r"^[A-Z]{3}$")
            self.assertNotIn(row["code"], seen_codes)
            self.assertTrue(0 < len(row["name"]) <= 64)
            self.assertTrue(0 < len(row["symbol"]) <= 12)
            self.assertIn(row["symbol_position"], ("before", "after"))
            self.assertIs(type(row["default_decimal_digits"]), int)
            self.assertTrue(0 <= row["default_decimal_digits"] <= 9)
            self.assertTrue(0 < len(row["countries"]) <= 249)
            seen_codes.add(row["code"])
            for country in row["countries"]:
                self.assertRegex(country, r"^[A-Z]{2}$")
                self.assertIn(country, canonical)
                self.assertNotIn(country, seen_countries)
                seen_countries.add(country)
        self.assertTrue(canonical - seen_countries <= {"AQ", "BT", "HT", "LS", "PA", "PS", "ZW"})

    def test_existing_currencies_unchanged(self):
        global_rows = {r["code"]: r for r in self.global_doc["currencies"]}
        for old in self.legacy["currencies"]:
            new = global_rows[old["code"]]
            self.assertTrue(set(old["countries"]) <= set(new["countries"]))
            self.assertEqual({k: v for k, v in old.items() if k != "countries"}, {k: v for k, v in new.items() if k != "countries"})

    def test_all_active_catalog_markets_have_currency(self):
        mapped = {cc: row["code"] for row in self.global_doc["currencies"] for cc in row["countries"]}
        required = {loc["country_code"] for item in self.catalog["items"] if item["status"] == "active" for loc in item["locations"]}
        self.assertTrue(required <= set(mapped), required - set(mapped))
        self.assertEqual(mapped["MY"], "MYR")
        self.assertEqual(mapped["EC"], "USD")
        self.assertEqual(mapped["NA"], "NAD")


if __name__ == "__main__":
    unittest.main()
