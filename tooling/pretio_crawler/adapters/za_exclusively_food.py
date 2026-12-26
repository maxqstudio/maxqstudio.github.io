"""Revalidate reviewed Exclusively Food local-delivery offers."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, utc_now_iso, USER_AGENT
from .cl_super10 import _image_live

BASE = "https://exclusivelyfood.co.za"
LISTING = BASE + "/specials/"
LOCATIONS = [{'type': 'city',
  'country_code': 'ZA',
  'country': 'South Africa',
  'province_code': 'ZA-EC',
  'province': 'Eastern Cape',
  'city_code': 'geonames:1006984',
  'city': 'East London'},
 {'type': 'city',
  'country_code': 'ZA',
  'country': 'South Africa',
  'province_code': 'ZA-EC',
  'province': 'Eastern Cape',
  'city_code': 'geonames:964420',
  'city': 'Gqeberha'}]
REVIEWED = {'obs24-exclusively-food-za-cookies-milk': ('https://exclusivelyfood.co.za/product/beacon-cookies-n-milk-slab-80g/',
                                            '1133',
                                            'BEACON COOKIES N MILK SLAB 80g',
                                            'https://exclusivelyfood.co.za/wp-content/uploads/2021/05/BEACON-COOKIES-N-MILK-SLAB-80g.jpg',
                                            'Beacon Cookies N Milk Slab 80G (online; East London / '
                                            'central Gqeberha, check delivery radius)'),
 'obs24-exclusively-food-za-forest-fruit-nut': ('https://exclusivelyfood.co.za/product/product-38/',
                                                '1127',
                                                'BEACON FOREST FRUIT AND NUT SLAB 80g',
                                                'https://exclusivelyfood.co.za/wp-content/uploads/2020/04/BEACON-FOREST-FRUIT-AND-NUT-SLAB-80g-01.jpg',
                                                'Beacon Forest Fruit And Nut Slab 80G (online; '
                                                'East London / central Gqeberha, check delivery '
                                                'radius)'),
 'obs24-exclusively-food-za-hazel-heaven': ('https://exclusivelyfood.co.za/product/product-39/',
                                            '1126',
                                            'BEACON HAZEL HEAVEN SLAB 80g',
                                            'https://exclusivelyfood.co.za/wp-content/uploads/2020/04/Beacon-Hazel-Heaven-80g.jpg',
                                            'Beacon Hazel Heaven Slab 80G (online; East London / '
                                            'central Gqeberha, check delivery radius)')}


class _ReviewedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if newurl != req.full_url + "?v=3df2295b05d9" or req.full_url not in {v[0] for v in REVIEWED.values()}:
            raise ValueError("Exclusively Food unexpected redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _page(url):
    opener = build_opener(_ReviewedRedirect())
    with opener.open(Request(url, headers={"User-Agent": USER_AGENT}), timeout=20) as response:
        if response.status != 200 or response.geturl() not in (url, url + "?v=3df2295b05d9"):
            raise ValueError("Exclusively Food product URL changed")
        data = response.read(1_500_001)
        if len(data) > 1_500_000:
            raise ValueError("Exclusively Food oversized response")
        return data.decode("utf-8")


class ZaExclusivelyFoodAdapter:
    name = "za_exclusively_food"
    country = "ZA"
    catalog_id = "exclusively-food-za-specials"
    retailer = "Exclusively Food"
    max_items = len(REVIEWED)

    def parse(self, page, ident, today, observed):
        url, sku, title, image, name = REVIEWED[ident]
        docs = [json.loads(s) for s in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        products = [item for doc in docs if isinstance(doc, dict) for item in doc.get("@graph", [])
                    if isinstance(item, dict) and item.get("@type") == "Product"]
        if len(products) != 1:
            raise ValueError("Exclusively Food product identity missing")
        product = products[0]
        if (product.get("@id") != url + "#product" or product.get("url") != url
                or product.get("sku") != sku or product.get("name") != title or product.get("image") != image):
            raise ValueError("Exclusively Food reviewed product changed")
        offers = product.get("offers")
        if not isinstance(offers, list) or len(offers) != 1:
            raise ValueError("Exclusively Food single offer required")
        offer = offers[0]
        if (offer.get("@type") != "Offer" or offer.get("url") != url
                or offer.get("priceCurrency") != "ZAR"
                or offer.get("seller") != {"@type":"Organization", "name":self.retailer, "url":BASE}):
            raise ValueError("Exclusively Food seller/currency changed")
        if offer.get("availability") == "https://schema.org/OutOfStock":
            return None
        if offer.get("availability") != "https://schema.org/InStock":
            raise ValueError("Exclusively Food unknown stock")
        specs = offer.get("priceSpecification")
        if not isinstance(specs, list) or len(specs) != 2:
            raise ValueError("Exclusively Food explicit price pair missing")
        sale, normal = specs
        if (sale.get("priceType") is not None or normal.get("priceType") != "https://schema.org/ListPrice"
                or any(s.get("@type") != "UnitPriceSpecification" or s.get("priceCurrency") != "ZAR" for s in specs)):
            raise ValueError("Exclusively Food price type changed")
        prices = [s.get("price") for s in specs]
        if not all(isinstance(p, str) and re.fullmatch(r"[0-9]+\.[0-9]{2}", p) for p in prices):
            raise ValueError("Exclusively Food invalid price")
        q, n = map(Decimal, prices)
        if offer.get("price") != prices[0] or q <= 0 or n <= 0:
            raise ValueError("Exclusively Food inconsistent price")
        # Independently require the retailer's standard and sale values.
        for key, expected in (("og:price:standard_amount", prices[1]), ("product:price:amount", prices[0]), ("product:sale_price:amount", prices[0]),
                              ("product:price:currency", "ZAR"), ("product:sale_price:currency", "ZAR")):
            if re.findall(r'<meta property="' + re.escape(key) + r'" content="([^"]+)"', page) != [expected]:
                raise ValueError("Exclusively Food visible metadata mismatch")
        if n <= q or 100 * (n - q) < 5 * n:
            return None
        start = datetime.fromisoformat(offer["validFrom"])
        end = datetime.fromisoformat(offer["validThrough"])
        if (start.utcoffset() != timedelta(hours=2) or end.utcoffset() != timedelta(hours=2)
                or start.time() != time(0) or end.time() != time(23, 59, 59)
                or end.date().isoformat() != offer.get("priceValidUntil")
                or end.date().isoformat() != sale.get("validThrough") or end < start):
            raise ValueError("Exclusively Food inconsistent campaign dates")
        if not start.date() <= today <= end.date():
            return None
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer,
                            country=self.country, product_name=name, normal_price=prices[1],
                            promo_price=prices[0], currency="ZAR", image_url=image, source_url=url,
                            observed_at=observed, locations=[x.copy() for x in LOCATIONS],
                            package_size="80 g", valid_from=start.date().isoformat(), valid_until=end.date().isoformat())

    def fetch(self, root, today: date):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [x for x in catalog["items"] if x["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != LOCATIONS:
            raise ValueError("Exclusively Food delivery scope changed")
        feed = json.loads((root / "pretio/promos/highlights/global/ZA.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in REVIEWED
                    or row["source_url"] != REVIEWED[row["id"]][0] or row["locations"] != LOCATIONS):
                raise ValueError("Exclusively Food unreviewed previous offer")
        observed = utc_now_iso()
        def fetch_one(ident):
            item = self.parse(_page(REVIEWED[ident][0]), ident, today, observed)
            if item and not _image_live(item.image_url):
                raise ValueError("Exclusively Food image unavailable")
            return item
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(fetch_one, REVIEWED) if x]
