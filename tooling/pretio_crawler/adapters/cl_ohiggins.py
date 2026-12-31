"""Refresh the three reviewed O'Higgins offers only in their verified cities."""
from __future__ import annotations

import json
import re
from html import unescape
from time import sleep

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live, _money

BASE = "https://supermercadoohiggins.cl"
LISTING = BASE + "/ofertas-de-la-semana"
BRANCHES = ("pm", "ah", "pv")
STORE_IDS = {BASE + "/sucursales/" + slug + "#store" for slug in (
    "puerto-montt-antonio-varas-1032", "ahorremas-puerto-montt",
    "puerto-varas-san-bernardo-301")}
LOCATIONS = [
    {"type": "city", "country_code": "CL", "country": "Chile",
     "province_code": "CL-LL", "province": "Los Lagos",
     "city_code": "CL-LL:" + slug, "city": city}
    for slug, city in (("puerto-montt", "Puerto Montt"), ("puerto-varas", "Puerto Varas"))
]
REVIEWED = (
    ("7732", "arroz-bonanza-l-esc-gr-2-1kg-7732", "Arroz Bonanza largo especial grado 2 1 kg",
     "Bonanza", "1 kg", "7808743600043"),
    ("7708", "milo-softpack-1-kilo-7708", "Milo Softpack 1 kg",
     "Milo", "1 kg", "7613030120582"),
    ("35811", "mayonesa-don-juan-clasica-800-grs-35811", "Mayonesa Don Juan Clásica 800 g",
     "Don Juan", "800 g", "7802351002701"),
)


def _one(pattern, html):
    values = re.findall(pattern, html, re.S)
    if len(values) != 1:
        raise ValueError("O'Higgins ambiguous or missing source field")
    return unescape(values[0]).strip()


def listing_prices(html, branch, today, row):
    dates = re.findall(r'<time dateTime="(\d{4}-\d{2}-\d{2})">', html)
    if dates != [today.isoformat()] or f'data-map-store="{branch}"' not in html:
        raise ValueError("O'Higgins listing date or branch not verified")
    path = "/" + row[1] + "?branch=" + branch
    cards = re.findall(r'<a class="product-link" href="' + re.escape(path)
                       + r'">(.*?)</a>', html, re.S)
    if not cards:
        return None
    if len(cards) != 1:
        raise ValueError("O'Higgins ambiguous listing card")
    card = cards[0]
    if _one(r"<h3>([^<]+)</h3>", card) != row[2]:
        raise ValueError("O'Higgins listing product changed")
    if 'class="product-amount on-sale"' not in card:
        return None
    promo = _money(_one(r'<div class="product-amount on-sale"><strong>([^<]+)</strong>', card))
    normal = _money(_one(r'<s>([^<]+)</s>', card))
    if promo is None or normal is None:
        raise ValueError("O'Higgins ambiguous listing price")
    return normal, promo


class ClOhigginsAdapter:
    name = "cl_ohiggins"
    country = "CL"
    catalog_id = "ohiggins-cl-puerto-montt-varas"
    retailer = "Supermercado O’Higgins"
    max_items = len(REVIEWED)

    def parse(self, html, row, prices, observed):
        sku, path, name, brand, size, ean = row
        url = BASE + "/" + path
        image = BASE + f"/fotos/productos/{sku}/{ean}.webp"
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
            doc = json.loads(raw)
            if isinstance(doc, dict) and doc.get("@type") == "Product":
                products.append(doc)
        if len(products) != 1:
            raise ValueError("O'Higgins missing exact product")
        p = products[0]
        if (p.get("sku"), p.get("gtin13"), p.get("name"), p.get("url"), p.get("image")) != (
                sku, ean, name, url, [image]) or p.get("brand", {}).get("name", "").lower() != brand.lower():
            raise ValueError("O'Higgins reviewed identity/image changed")
        o = p.get("offers") or {}
        if o.get("availability") == "https://schema.org/OutOfStock":
            return None
        if (o.get("@type") != "Offer" or o.get("url") != url or o.get("priceCurrency") != "CLP"
                or o.get("availability") != "https://schema.org/InStoreOnly"
                or o.get("itemCondition") != "https://schema.org/NewCondition"
                or {r.get("@id") for r in o.get("availableAtOrFrom", [])} != STORE_IDS
                or o.get("priceValidUntil") or o.get("validFrom")):
            raise ValueError("O'Higgins conditions, date or branch scope changed")
        promo = _money(_one(r'<strong class="[^"]+_sale">([^<]+)</strong>', html))
        normal = _money(_one(r'<s><span class="[^"]+_visuallyHidden">Precio normal </span>([^<]+)</s>', html))
        if (normal, promo) != prices or o.get("price") != promo:
            raise ValueError("O'Higgins branch/detail prices differ")
        if not 0 < promo < normal or (normal-promo)*100 < normal*5:
            return None
        return CrawledOffer(id="obs24-ohiggins-cl-"+sku, catalog_id=self.catalog_id,
                            retailer=self.retailer, country="CL", product_name=name,
                            normal_price=str(normal), promo_price=str(promo), currency="CLP",
                            brand=brand, package_size=size, barcode=ean, image_url=image,
                            source_url=url, observed_at=observed, locations=[r.copy() for r in LOCATIONS])

    def fetch(self, root, today):
        cat = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in cat["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != LOCATIONS:
            raise ValueError("O'Higgins catalog scope changed")
        listings = {b: http_get_text(LISTING+"?branch="+b) for b in BRANCHES}
        offers = []
        for row in REVIEWED:
            prices = [listing_prices(listings[b], b, today, row) for b in BRANCHES]
            if None in prices:
                continue
            if len(set(prices)) != 1:
                raise ValueError("O'Higgins branch prices differ")
            sleep(1)
            offer = self.parse(http_get_text(BASE+"/"+row[1]), row, prices[0], utc_now_iso())
            if offer:
                if not _image_live(offer.image_url):
                    raise ValueError("O'Higgins image unavailable")
                offers.append(offer)
        return offers
