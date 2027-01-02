"""Refresh the reviewed Vista Alegre tableware set; no inferred delivery or discounts."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_province_locations, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.tiendaporcelana.es"
LISTING = BASE + "/ofertas-y-descuentos-tiendaporcelana-vajillas-porcelana.html"
PDP = BASE + "/ornament-vajilla-set-18piezas-vista-alegre-porcelana-estilo-moderno.html"
TERMS = BASE + "/condiciones-del-servicio"
IMAGE = BASE + "/pub/media/catalog/product/cache/e573b859fea7eaa1d5ca8a06d4b4d9f6/o/r/ornament-vista-alegre-vajilla-18-piezas-gr.jpg"
NAME = "Vajilla 18 piezas Vista Alegre ORNAMENT"
ID = "obs24-tienda-porcelana-es-ornament-18"
CODES = ["geonames:"+x for x in ("2513413","2521383","2593109","2593111","2593112","2593113","3114710","3115609","3117732","3336897","3336898","3336899","3336900","3336901","3336902","3336903")]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Porcelana redirected; review required")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=12) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Porcelana unexpected URL")
        data = response.read(500001)
        if len(data) > 500000:
            raise ValueError("Porcelana response too large")
        return data.decode("utf-8")


def _one(values):
    if len(values) != 1:
        raise ValueError("Porcelana missing or ambiguous evidence")
    return values[0]


def _price(page, label, id_, kind):
    pattern = (r'<span class="price-label">'+label+r'</span>\s*<span\s+id="'+id_+
               r'"\s+data-price-amount="([0-9]+(?:\.[0-9]+)?)"\s+data-price-type="'+kind+
               r'"[^>]*>\s*<span class="price">([0-9]+,[0-9]{2})\s*€</span>')
    raw, visible = _one(re.findall(pattern, unescape(page)))
    value = Decimal(raw)
    if value != Decimal(visible.replace(",", ".")):
        raise ValueError("Porcelana visible price mismatch")
    return value


def _prices(page):
    return (_price(page, "Precio habitual", "old-price-1127", "oldPrice"),
            _price(page, "Precio especial", "product-price-1127", "finalPrice"))


class EsTiendaPorcelanaAdapter:
    name = "es_tienda_porcelana"
    country = "ES"
    retailer = "Tienda de la Porcelana"
    catalog_id = "tienda-porcelana-es-ofertas"
    max_items = 1

    def parse(self, listing, detail, locations, stamp):
        cards = re.findall(r'<li class="item product product-item">(.*?)</li>', listing, re.S)
        card = _one([c for c in cards if f'href="{PDP}"' in c and f'>{NAME}</a>' in c])
        old, current = _prices(card)
        box = _one(re.findall(r'<div class="price-box price-final_price" data-role="priceBox" data-product-id="1127"[^>]*>(.*?)</div>', detail, re.S))
        if _prices(box) != (old, current):
            raise ValueError("Porcelana listing/PDP price mismatch")
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S):
            # Retailer inserts literal newlines in description; identity fields are still exact.
            doc = json.loads(raw, strict=False)
            if isinstance(doc, dict) and doc.get("@type") == "Product":
                products.append(doc)
        p = _one(products)
        o = p.get("offers", {})
        if (p.get("name") != NAME or p.get("sku") != NAME or p.get("image") != IMAGE
                or p.get("brand", {}).get("name") != "Vista Alegre"
                or o.get("url") != PDP or o.get("priceCurrency") != "EUR"
                or Decimal(str(o.get("price"))) != current):
            raise ValueError("Porcelana product identity or price mismatch")
        if o.get("availability") != "https://schema.org/InStock":
            return None
        buttons = re.findall(r'<button\b[^>]*id="product-addtocart-button"[^>]*>', detail)
        if len(buttons) != 1 or "disabled" in buttons[0]:
            return None
        if not (old > current > 0 and (old-current)*100 >= old*5):
            return None
        return CrawledOffer(id=ID, catalog_id=self.catalog_id, retailer=self.retailer, country="ES",
                            product_name=NAME+" (online; confirm factory stock and delivery)",
                            normal_price=f"{old:.2f}", promo_price=f"{current:.2f}", currency="EUR",
                            image_url=IMAGE, source_url=PDP, observed_at=stamp, locations=locations,
                            brand="Vista Alegre", pack_count=18)

    def fetch(self, root, today):
        locations = canonical_province_locations(root, "ES", CODES)
        rows = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        row = _one([r for r in rows if r["id"] == self.catalog_id])
        if row.get("url") != LISTING or row.get("locations") != locations:
            raise ValueError("Porcelana changed catalog scope")
        prior = json.loads((root/"pretio/promos/highlights/global/ES.json").read_bytes())["items"]
        if any(r["catalog_id"] == self.catalog_id and (r["id"] != ID or r["locations"] != locations) for r in prior):
            raise ValueError("Porcelana contains unreviewed prior item")
        terms = _get(TERMS)
        if "El precio de los Gastos de Envío a Península" not in terms or "Las entregas en Baleares" not in terms:
            raise ValueError("Porcelana shipping scope changed")
        sleep(1)
        listing = _get(LISTING)
        sleep(1)
        offer = self.parse(listing, _get(PDP), locations, utc_now_iso())
        if offer is None:
            return []
        sleep(1)
        if not _image_live(offer.image_url):
            raise ValueError("Porcelana product image unavailable")
        return [offer]
