"""Refresh the reviewed Straits Market Singapore single-product sale."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import Request, urlopen

from ..models import CrawledOffer, http_get_json, http_get_text, utc_now_iso

BASE = "https://straitsmarket.com"
LISTING = BASE + "/sale/"
PDP = BASE + "/product/crab-meat-claw-227gr/"
API = BASE + "/wp-json/wc/store/v1/products/1373842"
DELIVERY = BASE + "/singapore-home-delivery/"
IMAGE = BASE + "/wp-content/uploads/2025/05/crabclaw.jpg"
LOCATION = {"type": "country", "country_code": "SG", "country": "Singapore"}
NAME = "Crab Meat Claw 227gr"


def _one(values):
    if len(values) != 1:
        raise ValueError("Straits Market ambiguous field")
    return next(iter(values))


def _prices(section):
    plain = unescape(section)
    return tuple(Decimal(_one(set(re.findall(label + r": \$([0-9]+\.[0-9]{2})\.</span>", plain))))
                 for label in ("Original price was", "Current price is"))


class SgStraitsMarketAdapter:
    name = "sg_straits_market"
    country = "SG"
    retailer = "Straits Market"
    catalog_id = "straits-market-sg-sale"
    max_items = 1

    def parse(self, listing, detail, product, delivery, observed):
        if (product.get("id") != 1373842 or product.get("sku") != "TFN13"
                or product.get("name") != NAME or product.get("permalink") != PDP
                or product.get("type") != "simple"):
            raise ValueError("Straits Market product identity changed")
        if any(product.get(k) is not True for k in ("on_sale", "is_in_stock", "is_purchasable")):
            return None
        images = product.get("images", [])
        if not images or images[0].get("id") != 1373909 or images[0].get("src") != IMAGE:
            raise ValueError("Straits Market exact image changed")
        if images[0].get("alt") != "Signature Catch crab meat claw 227g":
            raise ValueError("Straits Market package identity changed")
        p = product["prices"]
        if (p.get("currency_code") != "SGD" or p.get("currency_minor_unit") != 2
                or p.get("price_range") is not None or p.get("price") != p.get("sale_price")
                or not all(isinstance(p.get(k), str) and re.fullmatch(r"[0-9]+", p[k])
                           for k in ("regular_price", "sale_price"))):
            raise ValueError("Straits Market price contract")
        normal, promo = (Decimal(p[k]) / 100 for k in ("regular_price", "sale_price"))
        if not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
            return None
        cards = re.findall(r'<li class="([^"]*\bpost-1373842\b[^"]*)">(.*?)</li>', listing, re.S)
        if not cards:
            return None
        classes, card = _one(cards)
        if not {"sale", "instock", "purchasable", "product-type-simple"} <= set(classes.split()):
            return None
        if (f'href="{PDP}"' not in card or NAME not in card
                or 'data-product_id="1373842" data-product_sku="TFN13"' not in card
                or _prices(card) != (normal, promo)):
            raise ValueError("Straits Market listing differs from API")
        summary = _one(re.findall(r'<h1 class="product_title entry-title">([^<]+)</h1>(<p class="price">.*?</p>)', detail, re.S))
        if summary[0] != NAME or _prices(summary[1]) != (normal, promo):
            raise ValueError("Straits Market detail price mismatch")
        docs = [json.loads(raw) for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', detail, re.S)]
        docs = [node for doc in docs if isinstance(doc, dict) for node in doc.get("@graph", [doc])]
        d = _one([x for x in docs if isinstance(x, dict) and x.get("@type") == "Product" and x.get("@id") == PDP+"#product"])
        o = _one(d["offers"])
        if (d.get("name") != NAME or d.get("sku") != "TFN13" or d.get("image") != IMAGE
                or o.get("url") != PDP or o.get("priceCurrency") != "SGD"
                or o.get("availability") != "http://schema.org/InStock"
                or Decimal(str(o["price"])) != promo):
            raise ValueError("Straits Market structured product mismatch")
        if "Singapore home delivery service" not in delivery or "other residents living in Singapore" not in delivery:
            raise ValueError("Straits Market delivery coverage uncertain")
        return CrawledOffer(id="obs24-straits-market-sg-tfn13", catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name="Signature Catch Crab Meat Claw 227 g (chilled; online; tax and delivery at checkout)",
                            normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="SGD",
                            source_url=PDP, image_url=IMAGE, observed_at=observed,
                            locations=[LOCATION.copy()], brand="Signature Catch", package_size="227 g")

    def fetch(self, root, today):
        rows = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())["items"]
        c = _one([r for r in rows if r["id"] == self.catalog_id])
        if c["url"] != LISTING or c["locations"] != [LOCATION]:
            raise ValueError("Straits Market catalog scope changed")
        h = {"User-Agent":"PretioCatalog/1.0", "Accept":"text/html,application/json"}
        listing = http_get_text(LISTING, headers=h)
        sleep(1.1)
        p = http_get_json(API, headers=h)
        sleep(1.1)
        detail = http_get_text(PDP, headers=h)
        sleep(1.1)
        delivery = http_get_text(DELIVERY, headers=h)
        o = self.parse(listing, detail, p, delivery, utc_now_iso())
        if o:
            sleep(1.1)
            with urlopen(Request(o.image_url, headers={**h, "Accept":"image/jpeg"}), timeout=8) as response:
                if (response.status != 200 or response.geturl() != IMAGE
                        or response.headers.get_content_type() != "image/jpeg"
                        or not response.read(16).startswith(b"\xff\xd8\xff")):
                    raise ValueError("Straits Market image unavailable")
        return [o] if o else []
