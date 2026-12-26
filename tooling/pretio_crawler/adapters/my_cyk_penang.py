"""CYK Foodway Penang public fixed-price discounts (George Town online only)."""
from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from ..models import CrawledOffer, http_get_text, truncate_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.cykfoodway.com"
LISTINGS = (BASE + "/penang", BASE + "/penang-vegetables")
SKU = re.compile(r"PG-\d{5}")
IMAGE = re.compile(r"https://static\.wixstatic\.com/media/a2369d_[a-f0-9]+~mv2\.(?:jpg|png)/v1/fit/w_500,h_500,q_90/file\.(?:jpg|png)")
CITY = {"type":"city", "country_code":"MY", "country":"Malaysia", "province_code":"geonames:1733047",
        "province":"Penang", "city_code":"geonames:1735106", "city":"George Town"}


def _product_url(slug):
    if not isinstance(slug, str) or not slug or len(slug) > 150 or not all(c.isalnum() or c == "-" for c in slug):
        raise ValueError("invalid CYK product slug")
    return BASE + "/product-page/" + quote(slug, safe="-")


def _same_url(url, expected):
    if not isinstance(url, str):
        return False
    u = urlsplit(url)
    return u.scheme == "https" and u.netloc == "www.cykfoodway.com" and not u.query and not u.fragment and unquote(url) == unquote(expected)


def _walk(value):
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)


def _price_pair(normal, promo):
    n, p = Decimal(str(normal)), Decimal(str(promo))
    return n > p > 0 and 100 * (n-p) >= 5*n


class MyCykPenangAdapter:
    name = "my_cyk_penang"
    country = "MY"
    catalog_id = "cyk-foodway-my-penang"
    retailer = "CYK Foodway"
    max_items = 12

    def candidates(self, page):
        scripts = re.findall(r'<script type="application/json" id="wix-warmup-data">(.*?)</script>', page, re.S)
        if len(scripts) != 1:
            raise ValueError("CYK listing metadata missing")
        urls = {unquote(html.unescape(x)) for x in re.findall(r'href="(https://www\.cykfoodway\.com/product-page/[^"]+)"', page)}
        found = {}
        for row in _walk(json.loads(scripts[0])):
            sku = row.get("sku")
            if not isinstance(sku, str) or not SKU.fullmatch(sku) or row.get("currency") != "MYR":
                continue
            if row.get("isInStock") is not True or row.get("options") != [] or row.get("priceRange") is not None:
                continue
            try:
                if not _price_pair(row["price"], row["comparePrice"]):
                    continue
                url = _product_url(row["urlPart"])
                if unquote(url) not in urls:
                    continue
            except (ValueError, TypeError, KeyError, ArithmeticError):
                continue
            value = (url, Decimal(str(row["price"])), Decimal(str(row["comparePrice"])))
            if sku in found and found[sku] != value:
                raise ValueError("CYK ambiguous listing SKU")
            found[sku] = value
        return found

    def parse_product(self, page, url, sku, observed_at, prior=None, listing=None):
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        products = [p for p in docs if isinstance(p, dict) and p.get("@type") == "Product"]
        if len(products) != 1:
            raise ValueError("CYK product metadata missing")
        p = products[0]
        offer = p.get("offers", {})
        if (p.get("sku") != sku or not SKU.fullmatch(sku) or offer.get("@type") != "Offer"
                or not _same_url(offer.get("url"), url) or offer.get("priceCurrency") != "MYR"
                or offer.get("seller", {}).get("name") != self.retailer
                or offer.get("seller", {}).get("sameAs") != BASE):
            raise ValueError("CYK product identity mismatch")
        if offer.get("availability") == "https://schema.org/OutOfStock":
            return None
        if offer.get("availability") != "https://schema.org/InStock":
            raise ValueError("CYK availability missing")
        price_block = page.partition('data-hook="product-price"')[2].partition('product-page-details-3')[0]
        if not price_block or len(price_block) > 20000:
            raise ValueError("CYK product price block missing")
        old = re.findall(r'data-hook="formatted-secondary-price"[^>]*data-wix-original-price="MYR\s*([0-9]+\.[0-9]{2})"', price_block)
        new = re.findall(r'data-hook="formatted-primary-price"[^>]*data-wix-price="MYR\s*([0-9]+\.[0-9]{2})"', price_block)
        if 'data-hook="price-range-from"' in price_block:
            return None
        if not old and len(new) == 1 and Decimal(new[0]) == Decimal(str(offer["price"])):
            return None  # verified single current price, not evidence of a discount
        if len(old) != 1 or len(new) != 1 or Decimal(new[0]) != Decimal(str(offer["price"])):
            raise ValueError("CYK exact own-price pair missing")
        if not _price_pair(old[0], new[0]):
            return None
        if listing and (Decimal(old[0]), Decimal(new[0])) != listing:
            raise ValueError("CYK listing/product price mismatch")
        images = p.get("image", [])
        img = images[0].get("contentUrl", "") if isinstance(images, list) and images else ""
        if not IMAGE.fullmatch(img) or not isinstance(p.get("name"), str) or not p["name"].strip():
            raise ValueError("CYK product image or name missing")
        suffix = " (George Town online)"
        name = truncate_text(p["name"], 120-len(suffix)) + suffix
        # Preserve stable manually published labels only for the same SKU and exact image.
        if prior and prior["image_url"] == img:
            name = prior["product_name"]
        return CrawledOffer(id=f"obs24-cyk-my-{sku.lower()}", catalog_id=self.catalog_id,
            retailer=self.retailer, country=self.country, product_name=name,
            package_size=prior.get("package_size") if prior else None,
            normal_price=old[0], promo_price=new[0], currency="MYR", image_url=img,
            source_url=url, observed_at=observed_at, locations=[CITY.copy()])

    def fetch(self, root: Path, today: date):
        catalog = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows = [x for x in catalog["items"] if x["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["locations"] != [CITY] or rows[0]["url"] != LISTINGS[0]:
            raise ValueError("CYK catalog scope changed")
        feed = json.loads((root/"pretio/promos/highlights/global/MY.json").read_bytes())
        prior = {}
        for row in feed["items"]:
            if row["catalog_id"] != self.catalog_id:
                continue
            sku = row["id"].removeprefix("obs24-cyk-my-").upper()
            url = row["source_url"]
            slug = unquote(url).removeprefix(BASE+"/product-page/")
            if not SKU.fullmatch(sku) or not _same_url(url, _product_url(slug)) or row["locations"] != [CITY]:
                raise ValueError("CYK previous offer identity mismatch")
            prior[sku] = row
        if len(prior) > self.max_items:
            raise ValueError("CYK prior offers exceed adapter bound")
        candidates = {}
        for listing in LISTINGS:
            for sku,value in self.candidates(http_get_text(listing, max_bytes=3_500_000)).items():
                if sku in candidates and candidates[sku] != value:
                    raise ValueError("CYK inconsistent listing")
                candidates[sku] = value
        queue = [(sku, row["source_url"], None, row) for sku,row in prior.items()]
        for sku,(url,n,p) in candidates.items():
            if sku not in prior:
                queue.append((sku,url,(n,p),None))
        observed_at = utc_now_iso()
        def fetch_one(task):
            sku,url,prices,old = task
            try:
                item = self.parse_product(http_get_text(url,max_bytes=3_500_000),url,sku,observed_at,old,prices)
                if item and not _image_live(item.image_url):
                    raise ValueError("CYK image unavailable")
                return item
            except (OSError,ValueError,TypeError,KeyError,ArithmeticError):
                if old:
                    raise  # preserve previous catalog on transport/schema uncertainty
                return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            return [x for x in pool.map(fetch_one,queue[:self.max_items]) if x]
