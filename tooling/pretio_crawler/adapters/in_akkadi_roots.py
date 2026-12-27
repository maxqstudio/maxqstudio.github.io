"""Revalidate reviewed Akkadi Roots offers in Bengaluru only."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import unquote

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.akkadiroots.com"
LISTING = BASE + "/organic-desi-rice-rice-products"
APP_ID = "1380b703-ce81-ff05-f115-39571d94dfcd"
LOCATION = {'type': 'city',
 'country_code': 'IN',
 'country': 'India',
 'province_code': 'geonames:1267701',
 'province': 'Karnataka',
 'city_code': 'geonames:1277333',
 'city': 'Bengaluru'}
# Previously reviewed individual product identities, images and city scope.
REVIEWED = {'obs24-akkadi-in-rajamudi': ('https://www.akkadiroots.com/product-page/rajamudi-rice-organic-1kg',
                              'db31d7ce-0536-c280-80dd-35bc6afa21ee',
                              '699d7732-8f5f-4d9e-a39d-143b4d9580e8',
                              'Rajamudi Rice | ರಾಜಮುಡಿ ಅಕ್ಕಿ | Rajamudi Akki | '
                              '1Kg',
                              '',
                              'https://static.wixstatic.com/media/34363f_1863601086fd4f309e7dfd6655b847d6~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg',
                              'Rajamudi Rice 1 kg (online; image illustrative)',
                              '1 kg'),
 'obs24-akkadi-in-swarnasiri': ('https://www.akkadiroots.com/product-page/swarna-siri-sanna-rice-organic',
                                '91dee8fe-a53e-4dcf-b200-8e8a2cebbb64',
                                '8e55ddd3-4202-46df-bd76-6a4acb7a3e71',
                                'Swarnasiri Sanna Rice | ಸ್ವರ್ಣಸಿರಿ ಸಣ್ಣ ಅಕ್ಕಿ '
                                '| 1Kg',
                                'GRO0020',
                                'https://static.wixstatic.com/media/34363f_56a606d10cb34b9cac124d1b4db26a2d~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg',
                                'Swarnasiri Sanna Rice 1 kg (online; image '
                                'illustrative)',
                                '1 kg'),
 'obs24-akkadi-in-hmt-sanna': ('https://www.akkadiroots.com/product-page/dadaji-ramaji-rice-hmt-rice-organic-1kg',
                               'd07195df-4863-4638-94c8-4d8b58717565',
                               '9a6fe864-66b5-4e19-b487-102c99a7814a',
                               'HMT Sanna Rice | Ramaji Sanna Rice 1Kg',
                               '',
                               'https://static.wixstatic.com/media/34363f_d6122ae822d145ac9647c03fce87ef60~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg',
                               'HMT Ramaji Sanna Rice 1 kg (online; image '
                               'illustrative)',
                               '1 kg'),
 'obs24-akkadi-in-siddha-sanna': ('https://www.akkadiroots.com/product-page/siddha-sanna-rice',
                                  '2c14d837-e6a6-d24d-3c85-d590610eac8e',
                                  '1adff968-b59d-4e4e-ad96-1bd7c2e4ad5b',
                                  'Siddha Sanna Rice | ಸಿದ್ಧ ಸಣ್ಣ ಅಕ್ಕಿ 1Kg',
                                  '',
                                  'https://static.wixstatic.com/media/34363f_5353c3d4f9654f708227193397a58c81~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg',
                                  'Siddha Sanna Rice 1 kg (online; image '
                                  'illustrative)',
                                  '1 kg')}

class InAkkadiRootsAdapter:
    name = "in_akkadi_roots"
    country = "IN"
    catalog_id = "akkadi-roots-in-bengaluru-rice"
    retailer = "Akkadi Roots"
    max_items = len(REVIEWED)

    def parse(self, page, ident, observed):
        url, pid, vid, title, sku, image, name, size = REVIEWED[ident]
        slug = unquote(url.split("/product-page/", 1)[1])
        warm = re.findall(r'<script type="application/json" id="wix-warmup-data">(.*?)</script>', page, re.S)
        if len(warm) != 1:
            raise ValueError("Akkadi Roots product data missing")
        p = json.loads(warm[0])["appsWarmupData"][APP_ID]["productPage_INR_" + slug]["catalog"]["product"]
        if (p.get("id") != pid or p.get("name") != title or p.get("sku") != sku
                or p.get("urlPart") != slug or p.get("currency") != "INR"
                or p.get("isVisible") is not True or p.get("productType") != "physical"
                or p.get("options") != [] or p.get("customTextFields") != [] or p.get("fileFields") != []
                or p.get("subscriptionPlans") != {"list": [], "oneTimePurchase": None}):
            raise ValueError("Akkadi Roots identity/requirements changed")
        variants = p.get("productItems")
        if not isinstance(variants, list) or len(variants) != 1:
            raise ValueError("Akkadi Roots variant changed")
        v = variants[0]
        if (v.get("id") != vid or v.get("sku") != (sku or None)
                or v.get("isVisible") is not True or v.get("optionsSelections") != []
                or v.get("availableForPreOrder") is not False
                # Wix can encode no variant plans as {} or an empty list.
                or v.get("subscriptionPlans") not in ({}, {"list": []})
                or v.get("automaticDiscount") is not None or v.get("surcharge") != 0):
            raise ValueError("Akkadi Roots variant/requirements changed")
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        matches = [x for x in docs if isinstance(x, dict) and x.get("@type") == "Product"
                   and x.get("name") == title]
        if len(matches) != 1:
            raise ValueError("Akkadi Roots product evidence missing")
        doc = matches[0]
        o = doc["offers"]
        if (doc.get("sku") != (sku or None) or o.get("@type") != "Offer"
                or unquote(o.get("url", "")) != unquote(url) or o.get("priceCurrency") != "INR"
                or o.get("seller") != {"@type": "Organization", "name": "Akkadi Roots", "sameAs": BASE}
                or image not in [m.get("contentUrl") for m in doc.get("image", [])]
                or image not in [m.get("fullUrl") for m in p.get("media", [])]):
            raise ValueError("Akkadi Roots price page or reviewed image changed")
        if (p.get("isInStock") is not True or p["inventory"].get("status") != "in_stock"
                or v["inventory"].get("status") != "in_stock"
                or o.get("availability") != "https://schema.org/InStock"):
            raise ValueError("Akkadi Roots stock unavailable or uncertain")
        n, q = p.get("price"), p.get("discountedPrice")
        if (type(n) not in (int, float) or type(q) not in (int, float) or not n > 0 or not q > 0
                or p.get("comparePrice") != q or v.get("price") != n or v.get("comparePrice") != q
                or Decimal(str(o.get("price"))) != Decimal(str(q))):
            raise ValueError("Akkadi Roots price inconsistent")
        if q >= n or 100 * (Decimal(str(n)) - Decimal(str(q))) < 5 * Decimal(str(n)):
            return None
        if v.get("hasDiscount") is not True:
            raise ValueError("Akkadi Roots discount not confirmed")
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=name, normal_price=str(n), promo_price=str(q), currency="INR",
                            image_url=image, source_url=url, observed_at=observed,
                            locations=[LOCATION.copy()], package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["locations"] != [LOCATION] or rows[0]["url"] != LISTING:
            raise ValueError("Akkadi Roots catalog location or URL changed")
        feed = json.loads((root / "pretio/promos/highlights/global/IN.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in REVIEWED
                    or REVIEWED[row["id"]][0] != row["source_url"] or row["locations"] != [LOCATION]):
                raise ValueError("Akkadi Roots unreviewed prior item")
        observed = utc_now_iso()

        def fetch_one(ident):
            item = self.parse(http_get_text(REVIEWED[ident][0]), ident, observed)
            if item and not _image_live(item.image_url):
                raise ValueError("Akkadi Roots reviewed image unavailable")
            return item

        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(fetch_one, REVIEWED) if x]
