"""Refresh one reviewed Mandaue Foam variant, scoped to Metro Manila online stock."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_province_locations, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://mandauefoam.ph"
LISTING = BASE + "/collections/sale"
TERMS = BASE + "/pages/terms-conditions"
SLUG = "brighton-budget-sofa-bed"
NAME = "Brighton Budget Sofa Bed"
VARIANT = "43488627654834"
SKU = "79623"
PDP = BASE + "/products/" + SLUG + "?variant=" + VARIANT
IMAGE = BASE + "/cdn/shop/files/mandaue-foam-brighton-budget-sofa-bed-beige-1151819580.png?v=1760859961&width=1024"
ITEM = "obs24-mandaue-foam-ph-79623"
FORM = r"product-form-2040258625651-template--[0-9]+__main"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Mandaue Foam redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=12) as response:
        data = response.read(1500001)
        if response.status != 200 or response.geturl() != url or len(data) > 1500000:
            raise ValueError("Mandaue Foam unexpected response")
        return data.decode("utf-8")


def _one(items):
    if len(items) != 1:
        raise ValueError("Mandaue Foam missing/ambiguous evidence")
    return items[0]


def _markup(value):
    return re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", "", value, flags=re.S | re.I)


def _prices(markup):
    def money(tag, label):
        raw = _one(re.findall(r"<" + tag + r"\b[^>]*>\s*<span class=\"sr-only\">" + label
                              + r"</span>\s*₱([0-9,]+\.[0-9]{2})\s*</" + tag + ">", markup, re.S))
        if not re.fullmatch(r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3})*|[1-9][0-9]*)\.[0-9]{2}", raw):
            raise ValueError("Mandaue Foam invalid price")
        return Decimal(raw.replace(",", ""))
    return money("compare-at-price", "Regular price"), money("sale-price", "Sale price")


class PhMandaueFoamAdapter:
    name = "ph_mandaue_foam"
    country = "PH"
    catalog_id = "mandaue-foam-ph-metro-manila-sale"
    retailer = "Mandaue Foam"
    max_items = 1

    def parse(self, listing, detail, locations, stamp):
        cards = re.findall(r'<product-card\b[^>]*handle="' + SLUG + r'"[^>]*>.*?</product-card>', _markup(listing), re.S)
        if not cards:
            return None
        card = _one(cards)
        if f'href="/products/{SLUG}" class="bold" data-instant>{NAME}</a>' not in card:
            raise ValueError("Mandaue Foam listing identity changed")
        old, now = _prices(card)
        if not 0 < now < old or (old-now)*100 < old*5:
            return None
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("@type") == "Product":
                products.append(data)
        product = _one(products)
        if (product.get("name") != NAME or product.get("url") != BASE + "/products/" + SLUG
                or not isinstance(product.get("image"), dict) or product["image"].get("url") != IMAGE
                or product["image"].get("name") != "#color_Beige"):
            raise ValueError("Mandaue Foam product/image identity changed")
        offer = _one([o for o in product["offers"] if o.get("url") == PDP])
        if (offer.get("name"), offer.get("sku"), offer.get("priceCurrency")) != ("Beige", SKU, "PHP"):
            raise ValueError("Mandaue Foam variant/currency changed")
        if offer.get("availability") == "https://schema.org/OutOfStock":
            return None
        if offer.get("availability") != "https://schema.org/InStock" or Decimal(str(offer.get("price"))) != now:
            raise ValueError("Mandaue Foam offer stock or price changed")
        page = _markup(detail)
        blocks = re.findall(r'<div\b([^>]*data-variant-id="' + VARIANT + r'"[^>]*)>(.*?)</div>', page, re.S)
        attrs, stock = _one(blocks)
        if "warehouse-list__variant" not in attrs or re.search(r"\bhidden\b", attrs):
            raise ValueError("Mandaue Foam selected variant uncertain")
        in_stock = _one(re.findall(r'<p class="warehouse-list__item">Metro Manila Area:<span class="warehouse-list__status warehouse-list__status--(in-stock|out-of-stock)">(In stock|Out of stock)</span></p>', stock))
        if in_stock == ("out-of-stock", "Out of stock"):
            return None
        if in_stock != ("in-stock", "In stock"):
            raise ValueError("Mandaue Foam regional stock inconsistent")
        price_lists = re.findall(r"<price-list\b[^>]*>(.*?)</price-list>", page, re.S)
        main_lists = [p for p in price_lists if re.search(r'<sale-price\b[^>]*form="' + FORM + r'"', p, re.S)]
        if not main_lists or any(_prices(p) != (old, now) for p in main_lists):
            raise ValueError("Mandaue Foam displayed price changed")
        if f'name="id" value="{VARIANT}"' not in page or not re.search(r'<button\b[^>]*type="submit"[^>]*>\s*Add to cart</button>', page, re.S):
            raise ValueError("Mandaue Foam purchase selection changed")
        return CrawledOffer(id=ITEM, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=NAME+" (Beige, Metro Manila online; delivery extra)",
                            normal_price=f"{old:.2f}", promo_price=f"{now:.2f}", currency="PHP",
                            image_url=IMAGE, source_url=PDP, observed_at=stamp, locations=locations, variant="Beige")

    def fetch(self, root, today):
        loc = canonical_province_locations(root, "PH", ["geonames:7521311"])
        rows = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())["items"]
        cat = _one([r for r in rows if r["id"] == self.catalog_id])
        if cat.get("url") != LISTING or cat.get("locations") != loc or cat.get("status") != "active":
            raise ValueError("Mandaue Foam catalog scope changed")
        prior = json.loads((root / "pretio/promos/highlights/global/PH.json").read_bytes())["items"]
        if any(i["catalog_id"] == self.catalog_id and (i["id"] != ITEM or i["locations"] != loc) for i in prior):
            raise ValueError("Mandaue Foam unreviewed prior item")
        if "Selling prices are not inclusive of the delivery charge." not in _markup(_get(TERMS)):
            raise ValueError("Mandaue Foam delivery terms changed")
        sleep(1)
        listing = _get(LISTING)
        sleep(1)
        result = self.parse(listing, _get(PDP), loc, utc_now_iso())
        if result is None:
            return []
        if not _image_live(result.image_url):
            raise ValueError("Mandaue Foam image unavailable")
        return [result]
