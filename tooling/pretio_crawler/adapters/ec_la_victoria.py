"""Refresh the reviewed La Victoria Ecuador online offer; no inferred expiry."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import Request, urlopen

from ..models import CrawledOffer, http_get_json, http_get_text, utc_now_iso

BASE = "https://lavictoria.ec"
LISTING = BASE + "/categoria-producto/ofertas/"
PDP = BASE + "/producto/base-portatil-pequena-para-proyector-wbba02-wanbo/"
API = BASE + "/wp-json/wc/store/v1/products/99332"
TERMS = BASE + "/terminos-y-condiciones/"
IMAGE = BASE + "/wp-content/uploads/2026/06/BASE-PORTATIL-PEQUENA-PARA-PROYECTOR-WBBA02-WANBO-1.jpg"
NAME = "Base Portátil Pequeña para Proyector WBBA02 Wanbo"
SKU = "6970885350610"
LOCATION = {"type": "country", "country_code": "EC", "country": "Ecuador"}


def _one(values):
    if len(values) != 1:
        raise ValueError("La Victoria ambiguous field")
    return next(iter(values))


def _prices(section):
    section = unescape(section)
    return tuple(Decimal(_one(set(re.findall(label + r": \$([0-9]+,[0-9]{2})\.</span>", section))).replace(",", "."))
                 for label in ("Original price was", "Current price is"))


class EcLaVictoriaAdapter:
    name = "ec_la_victoria"
    country = "EC"
    retailer = "La Victoria"
    catalog_id = "la-victoria-ec-ofertas"
    max_items = 1

    def parse(self, listing, detail, p, terms, observed):
        if (p.get("id") != 99332 or p.get("sku") != SKU or p.get("name") != NAME
                or p.get("permalink") != PDP or p.get("type") != "simple"):
            raise ValueError("La Victoria product identity changed")
        if any(p.get(k) is not True for k in ("on_sale", "is_in_stock", "is_purchasable")):
            return None
        images = p.get("images", [])
        if not images or images[0].get("id") != 99333 or images[0].get("src") != IMAGE:
            raise ValueError("La Victoria primary image changed")
        prices = p["prices"]
        if (prices.get("currency_code") != "USD" or prices.get("currency_minor_unit") != 2
                or prices.get("price_range") is not None or prices.get("price") != prices.get("sale_price")
                or not all(isinstance(prices.get(k), str) and re.fullmatch(r"[0-9]+", prices[k])
                           for k in ("regular_price", "sale_price"))):
            raise ValueError("La Victoria price contract")
        normal, promo = (Decimal(prices[k])/100 for k in ("regular_price", "sale_price"))
        if not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
            return None
        cards = re.findall(r'<div class="([^"]*\bporto-tb-item\b[^"]*\bpost-99332\b[^"]*)">(.*?)(?=<div class="[^"]*\bporto-tb-item\b|\Z)', listing, re.S)
        if not cards:
            return None
        classes, card = _one(cards)
        if not {"sale", "instock", "purchasable", "product-type-simple"} <= set(classes.split()):
            return None
        if (f'href="{PDP}"' not in card or NAME not in card
                or f'data-product_id="99332" data-product_sku="{SKU}"' not in card
                or _prices(card) != (normal, promo)):
            raise ValueError("La Victoria listing and API mismatch")
        title = _one(re.findall(r'<h1 class="page-title">([^<]+)</h1>', detail))
        price = _one(re.findall(r'<div class="single-product-price">(<p class="price">.*?</p>)\s*</div>', detail, re.S))
        if unescape(title) != NAME or _prices(price) != (normal, promo):
            raise ValueError("La Victoria detail and API mismatch")
        docs = [json.loads(raw) for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', detail, re.S)]
        nodes = [node for doc in docs if isinstance(doc, dict) for node in doc.get("@graph", [doc])]
        product = _one([d for d in nodes if isinstance(d, dict) and d.get("@type") == "Product" and d.get("@id") == PDP+"#richSnippet"])
        offer = product["offers"]
        spec = offer["priceSpecification"]
        # Structured price is explicitly tax-exclusive. Gross API and both
        # displayed prices agree; do not treat the structured price as gross.
        net = Decimal(str(offer["price"]))
        if (product.get("sku") != SKU or product.get("name") != NAME+" - La Victoria - Ecuador"
                or product["image"][0].get("url") != IMAGE
                or product.get("brand", {}).get("name") != "WANBO"
                or offer.get("url") != PDP or offer.get("priceCurrency") != "USD"
                or offer.get("availability") != "http://schema.org/InStock"
                or offer.get("seller", {}).get("name") != "LA VICTORIA"
                or spec.get("valueAddedTaxIncluded") not in (False, "false")
                or spec.get("priceCurrency") != "USD" or Decimal(str(spec["price"])) != net
                or not (0 < net < promo)):
            raise ValueError("La Victoria structured product mismatch")
        if ("incluyen IVA" not in terms or "a nivel nacional, a través de las empresas de courier Servientrega o Laar Courier" not in terms):
            raise ValueError("La Victoria tax or delivery scope uncertain")
        return CrawledOffer(id="obs24-la-victoria-ec-wbba02", catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name="Base portátil para proyector Wanbo WBBA02 (online; IVA incluido; envío aparte)",
                            normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="USD",
                            source_url=PDP, image_url=IMAGE, observed_at=observed,
                            locations=[LOCATION.copy()], brand="WANBO", barcode=SKU)

    def fetch(self, root, today):
        rows = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        c = _one([r for r in rows if r["id"] == self.catalog_id])
        if c["url"] != LISTING or c["locations"] != [LOCATION]:
            raise ValueError("La Victoria catalog scope changed")
        h = {"User-Agent": "PretioCatalog/1.0", "Accept": "text/html,application/json"}
        listing = http_get_text(LISTING, headers=h)
        sleep(1.1)
        p = http_get_json(API, headers=h)
        sleep(1.1)
        detail = http_get_text(PDP, headers=h)
        sleep(1.1)
        terms = http_get_text(TERMS, headers=h)
        o = self.parse(listing, detail, p, terms, utc_now_iso())
        if o:
            sleep(1.1)
            with urlopen(Request(IMAGE, headers={**h, "Accept": "image/jpeg"}), timeout=8) as resp:
                if (resp.status != 200 or resp.geturl() != IMAGE
                        or resp.headers.get_content_type() != "image/jpeg"
                        or not resp.read(16).startswith(b"\xff\xd8\xff")):
                    raise ValueError("La Victoria image unavailable")
        return [o] if o else []
