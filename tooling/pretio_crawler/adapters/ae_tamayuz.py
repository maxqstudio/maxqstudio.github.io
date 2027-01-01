"""Revalidate one reviewed Dubai Tamayuz retail sale using current Store API and HTML."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep

from ..models import CrawledOffer, http_get_json, http_get_text, utc_now_iso
from .ae_anvve import LOCATION
from .cl_super10 import _image_live

BASE = "https://tamayuztrading.com"
LISTING = BASE + "/"
PDP = BASE + "/product/jordan-olive-oil-1000-ml/"
API = BASE + "/wp-json/wc/store/v1/products/6689"
DELIVERY = BASE + "/online-grocery-in-dubai/"
IMAGE = BASE + "/wp-content/uploads/2023/03/9ecace85a8.jpg"
THUMB = IMAGE.replace(".jpg", "-300x300.jpg")
NAME = "Jordan Olive Oil 1000 ML"
SKU = "OLO4"


def _one(values):
    if len(values) != 1:
        raise ValueError("Tamayuz missing or ambiguous field")
    return values[0]


def _prices(section):
    values = []
    for tag in ("del", "ins"):
        raw = _one(re.findall(r"<" + tag + r'[^>]*>\s*<span class="woocommerce-Price-amount amount"><bdi>([0-9]+\.[0-9]{2})&nbsp;<span class="woocommerce-Price-currencySymbol">([^<]+)</span></bdi></span></' + tag + ">", section))
        if unescape(raw[1]) != "د.إ":
            raise ValueError("Tamayuz visible currency mismatch")
        values.append(Decimal(raw[0]))
    return tuple(values)


class AeTamayuzAdapter:
    name = "ae_tamayuz"
    country = "AE"
    catalog_id = "tamayuz-ae-dubai-online"
    retailer = "Tamayuz Trading"
    max_items = 1

    def parse(self, listing, detail, product, delivery, observed):
        if (product.get("id") != 6689 or product.get("sku") != SKU
                or product.get("name") != NAME or product.get("permalink") != PDP
                or product.get("type") != "simple"):
            raise ValueError("Tamayuz reviewed identity changed")
        if any(product.get(k) is not True for k in ("on_sale", "is_purchasable", "is_in_stock")):
            return None
        weight = _one([a for a in product.get("attributes", []) if a.get("taxonomy") == "pa_weight"])
        if (weight.get("has_variations") is not False
                or [t.get("name") for t in weight.get("terms", [])] != ["1000 ML"]):
            raise ValueError("Tamayuz package size uncertain")
        image = _one(product.get("images", []))
        if image.get("id") != 6690 or image.get("src") != IMAGE or image.get("thumbnail") != THUMB:
            raise ValueError("Tamayuz reviewed picture changed")
        prices = product["prices"]
        if (prices.get("currency_code") != "AED" or prices.get("currency_minor_unit") != 2
                or prices.get("price_range") is not None or prices.get("price") != prices.get("sale_price")
                or not all(isinstance(prices.get(k), str) and re.fullmatch(r"[0-9]+", prices[k])
                           for k in ("regular_price", "sale_price"))):
            raise ValueError("Tamayuz price contract changed")
        normal, promo = (Decimal(prices[k]) / 100 for k in ("regular_price", "sale_price"))
        if not (normal > promo > 0 and (normal - promo) * 100 >= normal * 5):
            return None
        cards = re.findall(r'<li class="([^"]*\bpost-6689\b[^"]*)">(.*?)</li>', listing, re.S)
        if not cards:
            return None
        classes, card = _one(cards)
        if not {"sale", "instock", "purchasable", "product-type-simple"} <= set(classes.split()):
            return None
        if (f'href="{PDP}"' not in card or f'<h2 class="woocommerce-loop-product__title">{NAME}</h2>' not in card
                or f'src="{THUMB}"' not in card or f'data-product_id="6689" data-product_sku="{SKU}"' not in card
                or _prices(card) != (normal, promo)):
            raise ValueError("Tamayuz listing differs from API")
        sections = re.split(r'<h1 class="product_title entry-title[^"]*">', detail)
        if len(sections) != 2:
            raise ValueError("Tamayuz detail identity uncertain")
        body = sections[1].split("</form>", 1)[0]
        if (not body.startswith(NAME + "</h1>") or f'<span class="sku">{SKU}</span>' not in body
                or f'href="{BASE}/weight/1000-ml/" rel="tag">1000 ML</a>' not in body
                or 'name="add-to-cart" value="6689" class="single_add_to_cart_button' not in body
                or _prices(body) != (normal, promo)
                or not re.search(r'<img\b[^>]*class="attachment-full size-full wp-image-6690"[^>]*src="' + re.escape(IMAGE) + '"', detail)):
            raise ValueError("Tamayuz detail price, size or image mismatch")
        if "Tamayuz Trading delivers across all major Dubai zones" not in delivery:
            raise ValueError("Tamayuz Dubai delivery coverage changed")
        return CrawledOffer(id="obs24-tamayuz-ae-6689", catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name="Jordan Olive Oil 1000 ml (Dubai online; delivery at checkout)",
                            normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="AED",
                            source_url=PDP, image_url=IMAGE, observed_at=observed,
                            locations=[LOCATION.copy()], package_size="1000 ml")

    def fetch(self, root, today):
        rows = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())["items"]
        c = _one([r for r in rows if r["id"] == self.catalog_id])
        if c["url"] != LISTING or c["locations"] != [LOCATION]:
            raise ValueError("Tamayuz catalog scope changed")
        headers = {"User-Agent": "PretioCatalog/1.0", "Accept": "text/html"}
        listing = http_get_text(LISTING, headers=headers)
        sleep(1.1)
        product = http_get_json(API, headers={**headers, "Accept": "application/json"})
        sleep(1.1)
        detail = http_get_text(PDP, headers=headers)
        sleep(1.1)
        delivery = http_get_text(DELIVERY, headers=headers)
        item = self.parse(listing, detail, product, delivery, utc_now_iso())
        if item:
            sleep(1.1)
            if not _image_live(item.image_url):
                raise ValueError("Tamayuz reviewed image unavailable")
        return [item] if item else []
