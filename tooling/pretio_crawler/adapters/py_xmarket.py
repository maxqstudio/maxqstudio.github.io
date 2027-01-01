"""Refresh three reviewed XMarket products using public listing and product offers."""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from time import sleep

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://xmarket.com.py"
LISTING = BASE + "/collections/en-oferta"
LOCATION = {"type": "country", "country_code": "PY", "country": "Paraguay"}
# Product variant, path, exact JSON-LD name, display label, image path, brand.
REVIEWED = (
    ("49287517733165", "bobinas-de-papel-termico-80x44mm",
     "Bobinas de Papel Térmico 80x44mm", "Bobinas de papel térmico 80x44 mm",
     "bobinas-de-papel-termico-80x44mm-647796.jpg?v=1730905954", None),
    ("68346368852269", "cable-usb-tipo-c-ecopower-67",
     "Cable USB Tipo C Ecopower", "Cable USB Tipo C Ecopower",
     "4e272cdd-a59a-425b-abe1-93bd33811525.jpg?v=1795658639", "Ecopower"),
    ("48778131996973", "adaptador-de-enchufe-universal-triple",
     "Adaptador De Enchufe Universal Triple", "Adaptador de enchufe universal triple",
     "adaptador-de-enchufe-universal-triple-132309.jpg?v=1730905761", None),
)


def _price(html, kind):
    values = set(re.findall(r'<span class="xm-pricebox__' + kind + r'">([0-9.]+)Gs</span>', html))
    if len(values) != 1:
        raise ValueError("XMarket missing or ambiguous visible price")
    value = values.pop()
    if not re.fullmatch(r'(?:[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+)', value):
        raise ValueError("XMarket invalid PYG price")
    return Decimal(value.replace(".", ""))


class PyXmarketAdapter:
    name = "py_xmarket"
    country = "PY"
    catalog_id = "xmarket-py-en-oferta"
    retailer = "XMarket"
    max_items = len(REVIEWED)

    def parse(self, html, row, today, observed):
        vid, path, name, label, image_path, brand = row
        url = BASE + "/products/" + path
        image = BASE + "/cdn/shop/files/" + image_path
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
            doc = json.loads(raw)
            if isinstance(doc, dict) and doc.get("@type") == "Product":
                products.append(doc)
        if len(products) != 1:
            raise ValueError("XMarket missing exact product")
        p = products[0]
        if (p.get("name") != name or p.get("url") != url
                or p.get("image") != [image + "&width=1920"]
                or p.get("brand", {}).get("name") != (brand or "Genérico")):
            raise ValueError("XMarket reviewed identity/image changed")
        offers = p.get("offers")
        if not isinstance(offers, list) or len(offers) != 1:
            raise ValueError("XMarket ambiguous variant")
        o = offers[0]
        if (o.get("url") != url + "?variant=" + vid or o.get("@type") != "Offer"
                or o.get("itemCondition") != "https://schema.org/NewCondition"
                or o.get("priceCurrency") != "PYG"
                or o.get("shippingDetails", {}).get("shippingDestination", {}).get("addressCountry") != "PY"
                or o.get("shippingDetails", {}).get("shippingRate", {}).get("currency") != "PYG"):
            raise ValueError("XMarket offer identity, currency or delivery changed")
        if o.get("availability") == "https://schema.org/OutOfStock":
            return None
        if o.get("availability") != "https://schema.org/InStock":
            raise ValueError("XMarket availability uncertain")
        start, end = o.get("validFrom"), o.get("priceValidUntil")
        if not isinstance(start, str) or not isinstance(end, str):
            raise ValueError("XMarket promotion date missing")
        begin, finish = date.fromisoformat(start), date.fromisoformat(end)
        if finish < begin:
            raise ValueError("XMarket promotion date reversed")
        if not begin <= today <= finish:
            return None
        normal, promo = _price(html, "compare"), _price(html, "current")
        if Decimal(str(o.get("price"))) != promo:
            raise ValueError("XMarket visible price mismatch")
        if not 0 < promo < normal or (normal-promo)*100 < normal*5:
            return None
        # The store regenerated its structured year-end price validity on New Year's
        # Day even for products whose discount ended. Treat it as a current
        # eligibility check, not a guaranteed promotion end date.
        return CrawledOffer(id="obs24-xmarket-py-"+vid, catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name=label+" (online; envío aparte)",
                            normal_price=str(normal), promo_price=str(promo), currency="PYG",
                            source_url=url, image_url=image, observed_at=observed,
                            locations=[LOCATION.copy()], brand=brand)

    @staticmethod
    def listing_empty(listing):
        if f'<link rel="canonical" href="{LISTING}">' not in listing:
            raise ValueError("XMarket collection identity changed")
        links = re.findall(r'href="/products/[^"]+"', listing)
        empty = ('class="collection collection--empty w-full text-center" id="product-grid"' in listing
                 and 'No se encontró ningún producto' in listing)
        if empty and links:
            raise ValueError("XMarket inconsistent promotion listing")
        if not links and not empty:
            raise ValueError("XMarket unrecognised empty promotions listing")
        return empty

    def fetch(self, root, today):
        cat = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in cat["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != [LOCATION]:
            raise ValueError("XMarket catalog scope changed")
        listing = http_get_text(LISTING)
        if self.listing_empty(listing):
            return []
        offers = []
        for row in REVIEWED:
            path = "/products/" + row[1]
            if not re.search(r'href="' + re.escape(path) + r'(?:\?[^"]*)?"', listing):
                continue
            sleep(1.1)
            item = self.parse(http_get_text(BASE + path), row, today, utc_now_iso())
            if item:
                if not _image_live(item.image_url):
                    raise ValueError("XMarket image unavailable")
                offers.append(item)
        return offers
