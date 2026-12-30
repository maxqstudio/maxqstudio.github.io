"""Revalidate reviewed Mom's Harvest sugar-alternative offers in India."""
from __future__ import annotations
import json
import re
from html import unescape
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import unquote
from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.momsharvest.in"
LISTING = BASE + "/sugar-alternatives"
FAQ = BASE + "/faq"
APP_ID = "1380b703-ce81-ff05-f115-39571d94dfcd"
LOCATION = {"type":"country","country_code":"IN","country":"India"}
REVIEWED = {'obs24-moms-harvest-450': ('https://www.momsharvest.in/product-page/mom-s-harvest-organic-palm-jaggery-450-grams', '8455a3fb-5a45-5ff4-cee6-291cb96db034', '531e4b6a-7973-44aa-b5d6-76448398f67c', "MOM'S HARVEST Organic Palm Jaggery ( Karupatti ) 450 grams", 'B077MKP9Z3', 'https://static.wixstatic.com/media/2532a8_1c5171737ebc4300a826e24bd00672b4~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg', "Mom's Harvest Palm Jaggery 450 g (prepaid online; check shipping at checkout)", '450 g'), 'obs24-moms-harvest-900': ('https://www.momsharvest.in/product-page/mom-s-harvest-organic-palm-jaggery-karupatti-900-grams-single-pack', '7320e4e6-e7ea-4b40-83f5-a0745b9e8191', 'e9daca18-37f7-4411-893a-5fb40d443723', "MOM'S HARVEST Organic Palm Jaggery (Karupatti) 900 grams - Single Pack", 'MHOPJ9001', 'https://static.wixstatic.com/media/4d9fcb_f819b2793ca44bdaa960178d6b6224a4~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg', "Mom's Harvest Palm Jaggery 900 g (prepaid online; check shipping at checkout)", '900 g')}

class InMomsHarvestAdapter:
    name = "in_moms_harvest"
    country = "IN"
    catalog_id = "moms-harvest-in-sugar-alternatives"
    retailer = "Mom's Harvest"
    max_items = len(REVIEWED)

    def parse(self, listing, page, ident, observed):
        url, pid, vid, title, sku, image, name, size = REVIEWED[ident]
        slug = unquote(url.split("/product-page/", 1)[1])
        warm = re.findall(r'<script type="application/json" id="wix-warmup-data">(.*?)</script>', page, re.S)
        if len(warm) != 1:
            raise ValueError("Mom's Harvest product data missing")
        p = json.loads(warm[0])["appsWarmupData"][APP_ID]["productPage_INR_" + slug]["catalog"]["product"]
        if (p.get("id") != pid or p.get("name") != title or p.get("sku") != sku
                or p.get("urlPart") != slug or p.get("currency") != "INR"
                or p.get("isVisible") is not True or p.get("productType") != "physical"
                or p.get("options") != [] or p.get("customTextFields") != [] or p.get("fileFields") != []
                or p.get("subscriptionPlans") != {"list": [], "oneTimePurchase": None}):
            raise ValueError("Mom's Harvest identity/requirements changed")
        variants = p.get("productItems")
        if not isinstance(variants, list) or len(variants) != 1:
            raise ValueError("Mom's Harvest variant changed")
        v = variants[0]
        if (v.get("id") != vid or v.get("sku") != (sku or None)
                or v.get("isVisible") is not True or v.get("optionsSelections") != []
                or v.get("availableForPreOrder") is not False
                # Wix can encode no variant plans as {} or an empty list.
                or v.get("subscriptionPlans") not in ({}, {"list": []})
                or v.get("automaticDiscount") is not None or v.get("surcharge") != 0):
            raise ValueError("Mom's Harvest variant/requirements changed")
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        matches = [x for x in docs if isinstance(x, dict) and x.get("@type") == "Product"
                   and x.get("name") == title]
        if len(matches) != 1:
            raise ValueError("Mom's Harvest product evidence missing")
        doc = matches[0]
        o = doc["offers"]
        if (doc.get("sku") != (sku or None) or o.get("@type") != "Offer"
                or unquote(o.get("url", "")) != unquote(url) or o.get("priceCurrency") != "INR"
                or o.get("seller") != {"@type": "Organization", "name": "MOM'S HARVEST", "sameAs": BASE}
                or image not in [m.get("contentUrl") for m in doc.get("image", [])]
                or image not in [m.get("fullUrl") for m in p.get("media", [])]):
            raise ValueError("Mom's Harvest price page or reviewed image changed")
        if (p.get("isInStock") is not True or p["inventory"].get("status") != "in_stock"
                or v["inventory"].get("status") != "in_stock"
                or o.get("availability") != "https://schema.org/InStock"):
            raise ValueError("Mom's Harvest stock unavailable or uncertain")
        n, q = p.get("price"), p.get("discountedPrice")
        if (type(n) not in (int, float) or type(q) not in (int, float) or not n > 0 or not q > 0
                or p.get("comparePrice") != q or v.get("price") != n or v.get("comparePrice") != q
                or Decimal(str(o.get("price"))) != Decimal(str(q))):
            raise ValueError("Mom's Harvest price inconsistent")
        if q >= n or 100 * (Decimal(str(n)) - Decimal(str(q))) < 5 * Decimal(str(n)):
            return None
        # Match the independent category price text; no generic price/date inference.
        cards = [unescape(re.sub(r"<[^>]*>", " ", c)) for c in re.findall(r'<a[^>]*href="'+re.escape(url)+r'"[^>]*>(.*?)</a>', listing, re.S)]
        cards = [" ".join(c.split()) for c in cards if "Regular Price" in c and "Sale Price" in c]
        expected = f"Regular Price ₹{n:,.2f} Sale Price ₹{q:,.2f}"
        if not cards:
            return None
        if len(cards) != 1 or expected not in cards[0] or title not in cards[0]:
            raise ValueError("Mom's Harvest category price mismatch")
        if v.get("hasDiscount") is not True:
            raise ValueError("Mom's Harvest discount not confirmed")
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=name, normal_price=str(n), promo_price=str(q), currency="INR",
                            image_url=image, source_url=url, observed_at=observed,
                            locations=[LOCATION.copy()], package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["locations"] != [LOCATION] or rows[0]["url"] != LISTING:
            raise ValueError("Mom's Harvest catalog location or URL changed")
        feed = json.loads((root / "pretio/promos/highlights/global/IN.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in REVIEWED
                    or REVIEWED[row["id"]][0] != row["source_url"] or row["locations"] != [LOCATION]):
                raise ValueError("Mom's Harvest unreviewed prior item")
        faq = " ".join(unescape(re.sub(r"<[^>]*>", " ", http_get_text(FAQ))).split())
        if "every corner of India" not in faq or "do not offer Cash on Delivery" not in faq:
            raise ValueError("Mom's Harvest delivery scope changed")
        listing = http_get_text(LISTING)

        def fetch_one(ident):
            item = self.parse(listing,http_get_text(REVIEWED[ident][0], max_bytes=6_000_000), ident, utc_now_iso())
            if item and not _image_live(item.image_url):
                raise ValueError("Mom's Harvest reviewed image unavailable")
            return item

        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(fetch_one, REVIEWED) if x]
