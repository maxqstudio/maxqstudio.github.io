"""Refresh reviewed NAKI Store rice offers from public catalog and product pages."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.nakistore.in"
LISTING = BASE + "/category/all-products"
POLICY = BASE + "/refund-policy"
APP_ID = "a0c68605-c2e7-4c8d-9ea1-767f9770e087"
LOCATION = {"type": "country", "country_code": "IN", "country": "India"}
REVIEWED = {
    "obs24-naki-in-nakiblr06": (
        "buy-black-rice-online-chakhao-manipur-black-rice-350gm",
        "fc792eff-9a71-1ce2-18b7-46e1352ce501", "092d7c43-4e51-42e7-9598-068827cf5673",
        "NAKI Chak-Hao Black Rice — Buy Black Rice Online | Manipur Super food (350gm)",
        "NAKIBLR06", "9d47fb_e6963437adb64071b6a61d6bf1d542db~mv2.jpg", "NAKI Chak-Hao Black Rice"),
    "obs24-naki-in-nakibr05": (
        "buy-brown-rice-online-india",
        "c0ac150d-068e-eead-c7ce-dd140f151b61", "d225d2e7-3b54-495d-b48e-dd81d1e4c45f",
        "NAKI Organic Brown Rice Online — Buy Unpolished Single-Origin Brown Rice",
        "NAKIBR05", "9d47fb_38dbc209171d427e8c476b61ef03e212~mv2.jpg", "NAKI Brown Rice"),
}


def image_url(filename):
    return "https://static.wixstatic.com/media/" + filename + "/v1/fit/w_500,h_500,q_90/file.jpg"


def plain(s):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", s)).split())


class InNakiStoreAdapter:
    name = "in_naki_store"
    country = "IN"
    catalog_id = "naki-store-in-all-products"
    retailer = "Naki Store"
    max_items = len(REVIEWED)

    @staticmethod
    def validate_policy(policy):
        text = plain(policy)
        for phrase in ("We currently ship to addresses across India.",
                       "Your order will be processed only after we receive full payment.",
                       "The applicable shipping fee will be displayed at checkout"):
            if phrase not in text:
                raise ValueError("NAKI delivery or payment scope changed")

    def parse(self, listing, page, ident, observed):
        slug, pid, vid, title, sku, filename, label = REVIEWED[ident]
        url = BASE + "/product-page/" + slug
        image = image_url(filename)
        warm = re.findall(r'<script type="application/json" id="wix-warmup-data">(.*?)</script>', page, re.S)
        if len(warm) != 1:
            raise ValueError("NAKI product data missing")
        section = json.loads(warm[0])["appsWarmupData"][APP_ID][slug]
        p = section["product"]
        if (section.get("absoluteProductUrl") != url or p.get("id") != pid or p.get("sku") != sku
                or p.get("urlPart") != slug or p.get("name") != title or p.get("currency") != "INR"
                or p.get("isVisible") is not True or p.get("productType") != "physical"
                or p.get("options") != [] or p.get("customTextFields") != []
                or p.get("fileFields") not in (None, []) or p.get("itemDiscount") is not None
                or p.get("subscriptionPlans") != {"list": [], "oneTimePurchase": None}):
            raise ValueError("NAKI product identity or purchase requirements changed")
        variants = p.get("productItems")
        if not isinstance(variants, list) or len(variants) != 1:
            raise ValueError("NAKI variant count changed")
        v = variants[0]
        if (v.get("id") != vid or v.get("sku") != sku or v.get("isVisible") is not True
                or v.get("optionsSelections") != [] or v.get("availableForPreOrder") is not False
                or v.get("subscriptionPlans") != {"list": []} or v.get("automaticDiscount") is not None
                or v.get("surcharge") != 0):
            raise ValueError("NAKI variant requirements changed")
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        matches = [x for x in docs if isinstance(x, dict) and x.get("@type") == "Product"]
        if len(matches) != 1:
            raise ValueError("NAKI exact product schema missing")
        doc = matches[0]
        o = doc["offers"]
        if (doc.get("name") != title or doc.get("sku") != sku or o.get("@type") != "Offer"
                or o.get("url") != url or o.get("priceCurrency") != "INR"
                or o.get("seller") != {"@type": "Organization", "name": "Naki Store", "sameAs": BASE}
                or image not in [m.get("contentUrl") for m in doc.get("image", [])]
                or not any(m.get("fullUrl") == image and m.get("mediaType") == "PHOTO" for m in p.get("media", []))):
            raise ValueError("NAKI schema/image mismatch")
        if (p.get("isInStock") is not True or p["inventory"].get("status") != "in_stock"
                or v["inventory"].get("status") != "in_stock"
                or o.get("availability") != "https://schema.org/InStock"):
            raise ValueError("NAKI stock unavailable or uncertain")
        n, q = p.get("price"), p.get("discountedPrice")
        if (type(n) not in (int, float) or type(q) not in (int, float) or not n > 0 or not q > 0
                or p.get("comparePrice") != q or v.get("price") != n or v.get("comparePrice") != q
                or Decimal(str(o.get("price"))) != Decimal(str(q))):
            raise ValueError("NAKI price mismatch")
        if q >= n or (Decimal(str(n))-Decimal(str(q)))*100 < Decimal(str(n))*5:
            return None
        cards = [plain(c) for c in re.findall(r'<a[^>]*href="'+re.escape(url)+r'"[^>]*>(.*?)</a>', listing, re.S)]
        cards = [c for c in cards if "Regular Price" in c and "Sale Price" in c]
        if not cards:
            return None
        expected = f"Regular Price ₹{n:,.2f} Sale Price ₹{q:,.2f}"
        if len(cards) != 1 or expected not in cards[0] or title not in cards[0] or v.get("hasDiscount") is not True:
            raise ValueError("NAKI visible listing discount mismatch")
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=label+" 350 g (prepaid online; shipping extra)",
                            normal_price=str(n), promo_price=str(q), currency="INR", image_url=image,
                            source_url=url, observed_at=observed, locations=[LOCATION.copy()],
                            brand="NAKI", package_size="350 g")

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != [LOCATION]:
            raise ValueError("NAKI catalog scope changed")
        self.validate_policy(http_get_text(POLICY, max_bytes=2_500_000))
        sleep(1.1)
        listing = http_get_text(LISTING, max_bytes=4_000_000)
        if not re.search(r'<link[^>]*rel="canonical"[^>]*href="'+re.escape(LISTING)+r'"', listing):
            raise ValueError("NAKI catalog identity changed")
        offers = []
        for ident, row in REVIEWED.items():
            url = BASE + "/product-page/" + row[0]
            sleep(1.1)
            item = self.parse(listing, http_get_text(url, max_bytes=6_000_000), ident, utc_now_iso())
            if item:
                if not _image_live(item.image_url):
                    raise ValueError("NAKI product image unavailable")
                offers.append(item)
        return offers
