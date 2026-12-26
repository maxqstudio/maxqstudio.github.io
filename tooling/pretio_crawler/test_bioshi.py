"""Offline checks for Bioshi and global-only adapter routing."""
import hashlib
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from .adapters.es_bioshi import EsBioshiAdapter, BASE
from .builder import apply_crawler_results, _import_validators
from .models import AdapterResult

ROOT = Path(__file__).resolve().parents[2]
URL = BASE + "/es/products/test-cereal-12345"
LOCATION = [{"type": "country", "country_code": "ES", "country": "Spain"}]
NOW = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def fixture():
    product = {"@type": "Product", "sku": "12345", "name": "Test cereal 500 g",
               "image": "https://storage.googleapis.com/bioshi-sklep-zdjecia/hpeciai/abc123/test-cereal-12345_1.png",
               "offers": {"@type": "Offer", "price": "4.00", "priceCurrency": "EUR", "url": URL,
                          "availability": "https://schema.org/InStock",
                          "shippingDetails": {"shippingDestination": {"addressCountry": "ES"}}}}
    return ('<script type="application/ld+json">' + json.dumps(product) + '</script>'
            '<p class="price-history">Precio más bajo en los 30 días anteriores a la rebaja: <span>5,00&nbsp;€</span></p>'
            '<div class="price pdp-price">4,00&nbsp;€</div>'
            '<button data-action="add-detail" data-id="12345">Añadir a la cesta</button>'
            '<p>Compras una vez. Sin pedidos periódicos.</p>')


class BioshiTest(unittest.TestCase):
    def test_listing_and_eligible_product(self):
        adapter = EsBioshiAdapter()
        self.assertEqual(adapter.product_urls('<a href="/es/products/test-cereal-12345">a</a>'
                                            '<a href="/es/products/test-cereal-12345">b</a>'
                                            '<a href="/es/products/abc-23?x=1">c</a>'), [URL])
        offer = adapter.parse_product(fixture(), URL, LOCATION, NOW)
        self.assertIsNotNone(offer)
        self.assertEqual((offer.normal_price, offer.promo_price, offer.currency), ("5.00", "4.00", "EUR"))
        self.assertTrue(offer.id.startswith("obs24-"))
        self.assertIsNone(offer.valid_until)

    def test_reject_unverified_price_and_scope(self):
        for old, new in [("InStock", "OutOfStock"), ('"EUR"', '"PLN"'), ('"ES"', '"PL"'),
                         ("5,00", "4,05"), ("4,00", "3,00"),
                         ("12345_1.png", "12346_1.png"), ("Compras una vez.", "Suscripción."),
                         ("Precio más bajo en los 30 días anteriores a la rebaja:", "PVPR:"),
                         ('data-id="12345"', 'data-id="12346"')]:
            with self.subTest(old=old):
                self.assertIsNone(EsBioshiAdapter().parse_product(fixture().replace(old, new), URL, LOCATION, NOW))

    def test_existing_offer_precedes_reordered_listing_and_uncertainty(self):
        from datetime import date
        from unittest.mock import patch
        adapter = EsBioshiAdapter()
        offer = adapter.parse_product(fixture(), URL, LOCATION, NOW)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            feed = root / "pretio/promos/highlights/global/ES.json"
            feed.parent.mkdir(parents=True)
            feed.write_text(json.dumps({"items": [offer.to_v2_dict()]}))
            listing = "".join(f'<a href="/es/products/fresh-{i}">a</a>' for i in range(100, 120))
            calls = []
            def lookup(url):
                calls.append(url)
                if url.endswith("?promocja=1"):
                    return listing
                return fixture() if url == URL else ""
            module = "tooling.pretio_crawler.adapters.es_bioshi."
            with patch(module+"canonical_country_location", return_value=LOCATION), patch(
                    module+"http_get_text", side_effect=lookup), patch(module+"_image_live", return_value=True):
                result = adapter.fetch(root, date.today())
                self.assertEqual([x.id for x in result], [offer.id])
                self.assertEqual(len(calls), 1+adapter.max_items)
                self.assertIn(URL, calls)
            for invalid in ["", fixture().replace("PVPR", "unknown").replace("5,00", "unknown")]:
                with patch(module+"canonical_country_location", return_value=LOCATION), patch(
                        module+"http_get_text", side_effect=lambda url: listing if url.endswith("?promocja=1") else invalid):
                    with self.assertRaises(ValueError):
                        adapter.fetch(root, date.today())
            with patch(module+"canonical_country_location", return_value=LOCATION), patch(
                    module+"http_get_text", side_effect=lambda url: listing if url.endswith("?promocja=1") else fixture()), patch(
                    module+"_image_live", return_value=False):
                with self.assertRaises(ValueError):
                    adapter.fetch(root, date.today())
            self.assertTrue(adapter.confirmed_ineligible(fixture().replace("InStock", "OutOfStock"), URL))
            self.assertTrue(adapter.confirmed_ineligible(fixture().replace("5,00", "4,00"), URL))
            self.assertFalse(adapter.confirmed_ineligible(fixture().replace('"EUR"', '"PLN"'), URL))

    @unittest.skipUnless(Path("/usr/share/zoneinfo/zone.tab").is_file(), "IANA tzdata required")
    def test_global_only_writer(self):
        from datetime import date
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in ("pretio/data", "pretio/promos", "pretio/location/v2"):
                shutil.copytree(ROOT / relative, root / relative)
            d = root / "pretio/promos/highlights"
            # Normalize the fixture date using the existing legacy test baseline.
            dates = [date.fromisoformat(x["valid_until"]) for p in d.rglob("*.json")
                     for x in json.loads(p.read_bytes()).get("items", []) if x.get("valid_until")]
            as_of = min(dates)
            _import_validators(ROOT)
            import validate_global_highlights as gv
            from .global_mirror import sync_legacy_mirror
            shutil.rmtree(d / "global")
            sync_legacy_mirror(root, as_of=as_of, initialize=True)
            g = d / "global"
            index = json.loads((g / "index.json").read_bytes())
            zones = {x["code"]: x["timezone"] for x in index["countries"]}
            zones["ES"] = "Europe/Madrid"
            (g / "ES.json").write_text(json.dumps({"schema": "pretio.product_highlights.v2", "schema_version": 2,
                 "country": "ES", "currency": "EUR", "revision": "fixture", "generated_at": NOW, "items": []}))
            (g / "index.json").unlink()
            # Index builder expects an isolated staging directory.
            with tempfile.TemporaryDirectory() as stage:
                shutil.copytree(g, Path(stage) / "candidate")
                gv.build_candidate_index(root, Path(stage) / "candidate", zones,
                                         gv.load_zone_table(Path("/usr/share/zoneinfo/zone.tab")), as_of)
                shutil.copyfile(Path(stage) / "candidate/index.json", g / "index.json")
            def legacy():
                return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in d.rglob("*.json") if "global" not in p.relative_to(d).parts}
            before = legacy()
            offer = EsBioshiAdapter().parse_product(fixture(), URL, LOCATION, NOW)
            res = AdapterResult("es_bioshi", "ES", "bioshi-es-ofertas", "Bioshi", "ok", [offer])
            original = (g / "ES.json").read_bytes()
            dry = apply_crawler_results(root, [res], as_of=as_of, dry_run=True)
            self.assertEqual(dry["global_only"]["ES"]["after"], 1)
            self.assertEqual((g / "ES.json").read_bytes(), original)
            live = apply_crawler_results(root, [res], as_of=as_of)
            self.assertEqual(live["global_only"]["ES"]["after"], 1)
            self.assertEqual(before, legacy())
            self.assertEqual(json.loads((g / "ES.json").read_bytes())["items"], [offer.to_v2_dict()])
            from dataclasses import replace
            bad = AdapterResult("es_bioshi", "ES", "bioshi-es-ofertas", "Bioshi", "ok", [replace(offer, currency="USD")])
            dry = apply_crawler_results(root, [bad], as_of=as_of, dry_run=True)
            self.assertEqual(bad.status, "error")
            self.assertEqual(dry["global_only"]["ES"]["after"], 1)
            err = AdapterResult("es_bioshi", "ES", "bioshi-es-ofertas", "Bioshi", "error", [])
            apply_crawler_results(root, [err], as_of=as_of)
            self.assertEqual(json.loads((g / "ES.json").read_bytes())["items"], [offer.to_v2_dict()])
