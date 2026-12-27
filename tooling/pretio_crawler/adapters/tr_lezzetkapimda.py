"""Revalidate reviewed Lezzetkapımda offers in İzmit only."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import unquote

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.lezzetkapimda.com"
LISTING = BASE + "/category/f%C4%B1rsatlar"
APP_ID = "1380b703-ce81-ff05-f115-39571d94dfcd"
LOCATION = {'type': 'city',
 'country_code': 'TR',
 'country': 'Turkey',
 'province_code': 'geonames:742865',
 'province': 'Kocaeli',
 'city_code': 'geonames:745028',
 'city': 'İzmit'}
# Existing reviewed feed IDs, individual product and variant IDs, exact image and scope.
REVIEWED = {'obs24-lezzet-tr-soup': ('https://www.lezzetkapimda.com/product-page/6-l%C4%B1-avantaj-paketi-do%C4%9Fal-haz%C4%B1r-%C3%A7orbalar-6-x-660-ml',
                          '57bf070d-732e-497a-9a9b-71b9b64c8f53',
                          '67b4cb31-d718-4e03-9a79-0e9e22159ddc',
                          '6’lı Avantaj Paketi – Doğal Hazır Çorbalar  (6 x 660 ml)',
                          '',
                          'https://static.wixstatic.com/media/5a882e_7c69b68ffaf344f3989f1fc881af8b53~mv2.jpeg/v1/fit/w_500,h_500,q_90/file.jpg',
                          'Doğal Hazır Çorba Avantaj Paketi (online; delivery subject to address)',
                          '6 × 660 ml'),
 'obs24-lezzet-tr-cheesecake': ('https://www.lezzetkapimda.com/product-page/frambuazl%C4%B1-cheesecake-160-g-12-dilim-kutu',
                                'dcb36f2a-793a-4392-ac20-13b21371680a',
                                '0e752ab4-d630-4669-b138-09cb7acc6201',
                                'Frambuazlı Cheesecake 160 g 12 Dilim kutu ',
                                'P151',
                                'https://static.wixstatic.com/media/5a882e_9f74fef7d0d044f98371992520a06bea~mv2.webp/v1/fit/w_500,h_500,q_90/file.webp',
                                'Frambuazlı Cheesecake (online; delivery subject to address)',
                                '12 × 160 g'),
 'obs24-lezzet-tr-sultan': ('https://www.lezzetkapimda.com/product-page/premi%CC%87um-pasta-sultan-tatlisi-130-g-8-dilim',
                            'e1bb5e9a-16de-4ec7-ab0e-933fc5134c2c',
                            '33911acf-abfc-45e6-9868-61f54f57e283',
                            'PREMİUM PASTA SULTAN TATLISI 130 g 8 dilim ',
                            'P104',
                            'https://static.wixstatic.com/media/5a882e_bc7223397cbb4807b6558971897cd1ed~mv2.jpeg/v1/fit/w_500,h_500,q_90/file.jpg',
                            'Premium Pasta Sultan Tatlısı (online; delivery subject to address)',
                            '8 × 130 g')}

class TrLezzetkapimdaAdapter:
    name = "tr_lezzetkapimda"
    country = "TR"
    catalog_id = "lezzetkapimda-tr-izmit-firsatlar"
    retailer = "Lezzetkapımda"
    max_items = len(REVIEWED)

    def parse(self, page, ident, observed):
        url, pid, vid, title, sku, image, name, size = REVIEWED[ident]
        slug = unquote(url.split("/product-page/", 1)[1])
        warm = re.findall(r'<script type="application/json" id="wix-warmup-data">(.*?)</script>', page, re.S)
        if len(warm) != 1:
            raise ValueError("Lezzetkapımda product data missing")
        p = json.loads(warm[0])["appsWarmupData"][APP_ID]["productPage_TRY_" + slug]["catalog"]["product"]
        if (p.get("id") != pid or p.get("name") != title or p.get("sku") != sku
                or p.get("urlPart") != slug or p.get("currency") != "TRY"
                or p.get("isVisible") is not True or p.get("productType") != "physical"
                or p.get("options") != [] or p.get("customTextFields") != [] or p.get("fileFields") != []
                or p.get("subscriptionPlans") != {"list": [], "oneTimePurchase": None}):
            raise ValueError("Lezzetkapımda identity/requirements changed")
        variants = p.get("productItems")
        if not isinstance(variants, list) or len(variants) != 1:
            raise ValueError("Lezzetkapımda variant changed")
        v = variants[0]
        if (v.get("id") != vid or v.get("sku") != (sku or None)
                or v.get("isVisible") is not True or v.get("optionsSelections") != []
                or v.get("availableForPreOrder") is not False
                # Wix can encode no variant plans as {} or an empty list.
                or v.get("subscriptionPlans") not in ({}, {"list": []})
                or v.get("automaticDiscount") is not None or v.get("surcharge") != 0):
            raise ValueError("Lezzetkapımda variant/requirements changed")
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        matches = [x for x in docs if isinstance(x, dict) and x.get("@type") == "Product"
                   and x.get("name") == title]
        if len(matches) != 1:
            raise ValueError("Lezzetkapımda product evidence missing")
        doc = matches[0]
        o = doc["offers"]
        if (doc.get("sku") != (sku or None) or o.get("@type") != "Offer"
                or unquote(o.get("url", "")) != unquote(url) or o.get("priceCurrency") != "TRY"
                or o.get("seller") != {"@type": "Organization", "name": "Lezzetkapımda.com", "sameAs": BASE}
                or image not in [m.get("contentUrl") for m in doc.get("image", [])]
                or image not in [m.get("fullUrl") for m in p.get("media", [])]):
            raise ValueError("Lezzetkapımda price page or reviewed image changed")
        if (p.get("isInStock") is not True or p["inventory"].get("status") != "in_stock"
                or v["inventory"].get("status") != "in_stock"
                or o.get("availability") != "https://schema.org/InStock"):
            raise ValueError("Lezzetkapımda stock unavailable or uncertain")
        n, q = p.get("price"), p.get("discountedPrice")
        if (type(n) not in (int, float) or type(q) not in (int, float) or not n > 0 or not q > 0
                or p.get("comparePrice") != q or v.get("price") != n or v.get("comparePrice") != q
                or Decimal(str(o.get("price"))) != Decimal(str(q))):
            raise ValueError("Lezzetkapımda price inconsistent")
        if q >= n or 100 * (Decimal(str(n)) - Decimal(str(q))) < 5 * Decimal(str(n)):
            return None
        if v.get("hasDiscount") is not True:
            raise ValueError("Lezzetkapımda discount not confirmed")
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=name, normal_price=str(n), promo_price=str(q), currency="TRY",
                            image_url=image, source_url=url, observed_at=observed,
                            locations=[LOCATION.copy()], package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["locations"] != [LOCATION] or rows[0]["url"] != LISTING:
            raise ValueError("Lezzetkapımda catalog location or URL changed")
        feed = json.loads((root / "pretio/promos/highlights/global/TR.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in REVIEWED
                    or REVIEWED[row["id"]][0] != row["source_url"] or row["locations"] != [LOCATION]):
                raise ValueError("Lezzetkapımda unreviewed prior item")
        observed = utc_now_iso()

        def fetch_one(ident):
            item = self.parse(http_get_text(REVIEWED[ident][0]), ident, observed)
            if item and not _image_live(item.image_url):
                raise ValueError("Lezzetkapımda reviewed image unavailable")
            return item

        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(fetch_one, REVIEWED) if x]
