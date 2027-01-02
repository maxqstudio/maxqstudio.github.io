"""Revalidate a reviewed Whole And Natural four-pack with exact own-price evidence."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.wholeandnatural.com"
LISTING = BASE + "/specials/"
PDP = BASE + "/shibolim-salted-caramel-chocolate-rice-cake-crisps-pack-of-4/"
SHIPPING = BASE + "/shipping-returns/"
NAME = "Shibolim Salted Caramel Coated Multigrain Chips, 1.14 oz Bags (Pack of 4)"
IMAGE = "https://cdn11.bigcommerce.com/s-cw1rp75/images/stencil/1280x1280/products/4859/12821/BackgroundEraser_20240707_190154679__70834.1798424261.jpg?c=2"
ID = "obs24-whole-and-natural-us-4859"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Whole And Natural redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=12) as r:
        data = r.read(700001)
        if r.status != 200 or r.geturl() != url or len(data) > 700000:
            raise ValueError("Whole And Natural unexpected URL/response size")
        return data.decode("utf-8")


def _one(rows):
    if len(rows) != 1:
        raise ValueError("Whole And Natural missing or ambiguous source evidence")
    return rows[0]


def _prices(html):
    # Use only visible non-sale and sale values. Empty hidden MSRP fields are templates.
    out = []
    for section, attr in (("non-sale-price--withoutTax", "non-sale-price"), ("price--withoutTax", "price")):
        box = _one(re.findall(r'<div class="price-section price-section--withoutTax '+section+r'"\s*>(.*?)</div>', html, re.S))
        out.append(Decimal(_one(re.findall(r'<span data-product-'+attr+r'-without-tax[^>]*>\s*\$([0-9]+\.[0-9]{2})\s*</span>', box))))
    return tuple(out)


class UsWholeNaturalAdapter:
    name = "us_whole_natural"
    country = "US"
    retailer = "Whole And Natural"
    catalog_id = "whole-and-natural-us-deals"
    max_items = 1

    def parse(self, listing, detail, locations, stamp):
        cards = re.findall(r'<article\b[^>]*data-test="card-4859"[^>]*>.*?</article>', listing, re.S)
        if not cards:
            return None
        card = _one(cards)
        if f'href="{PDP}"' not in card or f'data-name="{NAME}"' not in card:
            raise ValueError("Whole And Natural listing identity changed")
        if "wan-card-soldout" in card or "data-button-type=\"add-cart\"" not in card:
            return None
        old, current = _prices(card)
        section = _one(re.findall(r'<section class="productView-details product-data">(.*?)</section>', detail, re.S))
        if f'<h1 class="productView-title">{NAME}</h1>' not in section or _prices(section) != (old, current):
            raise ValueError("Whole And Natural listing and product prices differ")
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S):
            p = json.loads(raw)
            if isinstance(p, dict) and p.get("@type") == "Product":
                products.append(p)
        p = _one(products)
        o = p.get("offers", {})
        if (p.get("name") != NAME or p.get("url") != PDP or p.get("gtin14") != "00852686051612"
                or p.get("brand", {}).get("name") != "Shibolim"
                or not p.get("image") or p["image"][0] != IMAGE
                or o.get("url") != PDP or o.get("priceCurrency") != "USD"
                or o.get("itemCondition") != "https://schema.org/NewCondition"
                or Decimal(str(o.get("price"))) != current
                or o.get("shippingDetails", {}).get("shippingDestination", {}).get("addressCountry") != "US"):
            raise ValueError("Whole And Natural product identity, price or shipping changed")
        if o.get("availability") != "https://schema.org/InStock":
            return None
        button = _one(re.findall(r'<input\b[^>]*id="form-action-addToCart"[^>]*>', detail))
        if "disabled" in button or 'value="Add to Cart"' not in button:
            return None
        if not old > current > 0 or (old-current)*100 < old*5:
            return None
        # No visible promo end date. The generic JSON-LD year-long offer field is not the sale period.
        return CrawledOffer(id=ID, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
            product_name="Shibolim Salted Caramel Coated Multigrain Chips 4 x 1.14 oz (online; excludes shipping)",
            normal_price=f"{old:.2f}", promo_price=f"{current:.2f}", currency="USD", image_url=IMAGE,
            source_url=PDP, observed_at=stamp, locations=locations, brand="Shibolim", package_size="4 x 1.14 oz", pack_count=4)

    def fetch(self, root, today):
        loc = canonical_country_location(root, self.country)
        catalogs = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        row = _one([r for r in catalogs if r["id"] == self.catalog_id])
        if row.get("url") != LISTING or row.get("locations") != loc:
            raise ValueError("Whole And Natural catalog scope changed")
        prior = json.loads((root/"pretio/promos/highlights/global/US.json").read_bytes())["items"]
        if any(r["catalog_id"] == self.catalog_id and (r["id"] != ID or r["locations"] != loc) for r in prior):
            raise ValueError("Whole And Natural unreviewed prior item")
        if "all 50 states and Puerto Rico" not in _get(SHIPPING):
            raise ValueError("Whole And Natural shipping scope changed")
        sleep(1)
        listing = _get(LISTING)
        sleep(1)
        offer = self.parse(listing, _get(PDP), loc, utc_now_iso())
        if offer is None:
            return []
        sleep(1)
        if not _image_live(offer.image_url):
            raise ValueError("Whole And Natural image unavailable")
        return [offer]
