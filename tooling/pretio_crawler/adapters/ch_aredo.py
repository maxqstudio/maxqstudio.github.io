"""Revalidate one reviewed Aredo furniture offer for Swiss online delivery."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.aredo.ch"
LISTING = BASE + "/collections/sale"
SHIPPING = BASE + "/pages/versandinformationen"
SLUG = "esstisch-saloon-160-200cm-ausziehbar-eiche-timber-look-keramikplatte-travertin"
PDP = BASE + "/products/" + SLUG
NAME = "Esstisch Saloon 160-200cm ausziehbar Eiche Timber look Keramikplatte Travertin"
IMAGE = BASE + "/cdn/shop/files/BC_Upload_87b0705b-ef32-4ef2-bafa-fc2c33e52331_1024x1024.jpg?v=1771707929"
ITEM = "obs24-aredo-ch-47675"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Aredo redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=12) as r:
        data = r.read(1500001)
        if r.status != 200 or r.geturl() != url or len(data) > 1500000:
            raise ValueError("Aredo unexpected URL or response")
        return data.decode("utf-8")


def _markup(s):
    return re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", "", s, flags=re.S | re.I)


def _one(values):
    if len(values) != 1:
        raise ValueError("Aredo missing or ambiguous evidence")
    return values[0]


def _money(s):
    if not re.fullmatch(r"CHF (?:[1-9][0-9]{0,2}(?:,[0-9]{3})*|[1-9][0-9]*)\.[0-9]{2}", s):
        raise ValueError("Aredo malformed CHF price")
    return Decimal(s[4:].replace(",", ""))


def _prices(s):
    old = _one(re.findall(r'<div\s+class="price__compare-at visible"\s+data-price-compare-container\s*>\s*'
                          r'<span class="visually-hidden">Ursprünglicher Preis</span>\s*'
                          r'<span class="money price__compare-at--single" data-price-compare>\s*([^<]+?)\s*</span>', s))
    now = _one(re.findall(r'<div class="price__current\s+(?:price__current--emphasize\s+)?price__current--on-sale" data-price-container>\s*'
                          r'<span class="visually-hidden">Aktueller Preis</span>\s*'
                          r'<span class="money" data-price>\s*([^<]+?)\s*</span>', s))
    return _money(old), _money(now)


class ChAredoAdapter:
    name = "ch_aredo"
    country = "CH"
    catalog_id = "aredo-ch-sale"
    retailer = "Aredo"
    max_items = 1

    def parse(self, listing, detail, loc, stamp):
        cards = re.split(r'(?=<div\s+class="productgrid--item\b[^>]*>\s*)', _markup(listing))
        matches = [c for c in cards if re.match(r'<div\s+class="productgrid--item\b[^>]*data-product-quickshop-url="/collections/sale/products/'+SLUG+r'"[^>]*>', c, re.S)]
        if not matches:
            return None
        card = _one(matches)
        title = _one(re.findall(r'<h3 class="productitem--title">\s*<a href="/collections/sale/products/'+SLUG+r'" data-product-page-link>\s*(.*?)\s*</a>', card, re.S))
        if unescape(title) != NAME:
            raise ValueError("Aredo listing title changed")
        old, now = _prices(card)
        if not 0 < now < old or (old-now)*100 < old*5:
            return None
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S):
            p = json.loads(raw)
            if isinstance(p, dict) and p.get("@type") == "Product":
                products.append(p)
        p = _one(products)
        if (p.get("name"), p.get("sku"), p.get("image"), p.get("brand", {}).get("name")) != (NAME, "47675", IMAGE, "Aredo"):
            raise ValueError("Aredo product identity changed")
        offer = p["offers"]
        if (offer.get("url") != PDP + "?variant=53908185809225"
                or offer.get("priceCurrency") != "CHF" or Decimal(str(offer.get("price"))) != now
                or offer.get("itemCondition") != "http://schema.org/NewCondition"
                or offer.get("seller", {}).get("name") != "Aredo"
                or offer.get("shippingDetails", {}).get("shippingDestination", {}).get("addressCountry") != "CH"):
            raise ValueError("Aredo structured price, seller or scope changed")
        if offer.get("availability") == "http://schema.org/OutOfStock":
            return None
        if offer.get("availability") != "http://schema.org/InStock":
            raise ValueError("Aredo stock ambiguous")
        page = _markup(detail)
        price_start = _one(list(re.finditer(r'<div class="price product__price[^"]*">', page)))
        if _prices(page[price_start.start():price_start.start()+3200]) != (old, now):
            raise ValueError("Aredo visible detail price changed")
        if not re.search(r'<button\b(?![^>]*\bdisabled\b)[^>]*data-product-atc[^>]*>\s*<span class="atc-button--text">\s*Zum Warenkorb hinzufügen', page, re.S) or 'zzgl. <a href="/pages/versandinformationen">Versandkosten</a>' not in page:
            raise ValueError("Aredo purchase or shipping evidence changed")
        return CrawledOffer(id=ITEM, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name="Esstisch Saloon 160–200 cm, Eiche Timber Look, Keramik Travertin (online; Versand extra)",
                            normal_price=f"{old:.2f}", promo_price=f"{now:.2f}", currency="CHF", brand="Aredo",
                            image_url=IMAGE, source_url=PDP, observed_at=stamp, locations=loc)

    def fetch(self, root, today):
        loc = canonical_country_location(root, "CH")
        rows = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())["items"]
        cat = _one([r for r in rows if r["id"] == self.catalog_id])
        if cat.get("url") != LISTING or cat.get("locations") != loc or cat.get("status") != "active":
            raise ValueError("Aredo catalog scope changed")
        prior = json.loads((root / "pretio/promos/highlights/global/CH.json").read_bytes())["items"]
        if any(i["catalog_id"] == self.catalog_id and (i["id"] != ITEM or i["locations"] != loc) for i in prior):
            raise ValueError("Aredo unreviewed prior item")
        if "Wir liefern in die ganze Schweiz." not in _markup(_get(SHIPPING)):
            raise ValueError("Aredo shipping scope changed")
        sleep(1)
        listing = _get(LISTING)
        sleep(1)
        result = self.parse(listing, _get(PDP), loc, utc_now_iso())
        if result is None:
            return []
        if not _image_live(result.image_url):
            raise ValueError("Aredo image unavailable")
        return [result]
