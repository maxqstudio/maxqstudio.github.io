"""Refresh one reviewed LMTD EG sale variant using public page data."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.lmtdeg.com"
LISTING = BASE + "/sale"
URL = BASE + "/product-page/bubble-pots"
IMAGE = "https://static.wixstatic.com/media/fa78fe_b720a709a2374de9a8eb57950eb7b73d~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg"
LOCATION = {"type": "country", "country_code": "EG", "country": "Egypt"}
VARIANT_ID = "8c7bc4ef-5616-409c-a5dc-d482b3c8a39f"


def _one(rows):
    if len(rows) != 1:
        raise ValueError("LMTD missing or ambiguous source field")
    return rows[0]


def _array(page, key, marker):
    arrays = []
    for match in re.finditer(r'"' + re.escape(key) + r'":', page):
        try:
            value = json.JSONDecoder().raw_decode(page[match.end():])[0]
        except json.JSONDecodeError:
            continue
        if isinstance(value, list) and value and isinstance(value[0], dict) and marker in value[0]:
            arrays.append(value)
    return _one(arrays)


def _visible(page, hook, attribute):
    tags = re.findall(r'<span\b[^>]*data-hook="' + re.escape(hook) + r'"[^>]*>([^<]+)</span>', page)
    value = unescape(_one(tags)).strip()
    attrs = re.findall(r'<span\b[^>]*data-hook="' + re.escape(hook) + r'"[^>]*' + attribute + r'="([^"]+)"', page)
    if value != unescape(_one(attrs)).strip():
        raise ValueError("LMTD price display mismatch")
    match = re.fullmatch(r"EGP\s+([0-9]+(?:,[0-9]{3})*\.[0-9]{2})", value)
    if not match:
        raise ValueError("LMTD malformed price")
    return Decimal(match.group(1).replace(",", ""))


class EgLmtdAdapter:
    name = "eg_lmtd"
    country = "EG"
    retailer = "LMTD EG"
    catalog_id = "lmtd-eg-sale"
    max_items = 1

    def parse(self, listing, detail, observed):
        cards = re.findall(r'<li\b[^>]*data-hook="product-list-grid-item"[^>]*>(.*?)</li>', listing, re.S)
        card = _one([c for c in cards if 'data-slug="bubble-pots"' in c])
        if f'href="{URL}"' not in card or 'data-hook="product-item-name">Bubble Pots</p>' not in card:
            raise ValueError("LMTD listing identity changed")
        normal = _visible(card, "product-item-price-before-discount", "data-wix-original-price")
        promo = _visible(card, "product-item-price-to-pay", "data-wix-price")
        if (_visible(detail, "formatted-secondary-price", "data-wix-original-price"),
                _visible(detail, "formatted-primary-price", "data-wix-price")) != (normal, promo):
            raise ValueError("LMTD listing/PDP prices disagree")
        products = []
        for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', detail, re.S):
            doc = json.loads(raw)
            if isinstance(doc, dict) and doc.get("@type") == "Product":
                products.append(doc)
        product = _one(products)
        offer = product.get("offers", {})
        if (product.get("name") != "Bubble Pots" or
                "18cm by 16cm" not in product.get("description", "") or
                not any(i.get("contentUrl") == IMAGE for i in product.get("image", [])) or
                offer.get("url") != URL or offer.get("priceCurrency") != "EGP" or
                offer.get("availability") != "https://schema.org/InStock" or
                offer.get("seller") != {"@type": "Organization", "name": self.retailer, "sameAs": BASE} or
                Decimal(str(offer.get("price"))) != promo):
            raise ValueError("LMTD product identity, image, availability or price changed")
        option = _one(_array(detail, "options", "selections"))
        grey = _one([s for s in option["selections"] if s.get("id") == 4])
        if option.get("title") != "Color" or (grey.get("key"), grey.get("description")) != ("Grey", "Grey"):
            raise ValueError("LMTD color mapping changed")
        row = _one([v for v in _array(detail, "productItems", "optionsSelections") if v.get("optionsSelections") == [4]])
        inventory = row.get("inventory", {})
        if (row.get("id") != VARIANT_ID or row.get("isVisible") is not True or
                row.get("availableForPreOrder") is not False or row.get("isTrackingInventory") is not True or
                row.get("hasDiscount") is not True or inventory.get("status") != "in_stock" or
                type(inventory.get("quantity")) is not int or inventory["quantity"] < 1 or
                (Decimal(str(row.get("price"))), Decimal(str(row.get("comparePrice")))) != (normal, promo)):
            raise ValueError("LMTD Grey inventory or price changed")
        if not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
            return None
        return CrawledOffer(id="obs24-lmtd-eg-bubble-pots-grey", catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name="Bubble Pot 18 × 16 cm (Grey; other colors pictured; check stock and delivery)",
                            normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="EGP",
                            source_url=URL, image_url=IMAGE, observed_at=observed,
                            locations=[LOCATION.copy()], variant="Grey")

    def fetch(self, root, today):
        catalog = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        entry = _one([r for r in catalog["items"] if r["id"] == self.catalog_id])
        if entry.get("url") != LISTING or entry.get("locations") != [LOCATION]:
            raise ValueError("LMTD catalog scope changed")
        feed = json.loads((root/"pretio/promos/highlights/global/EG.json").read_bytes())
        for old in feed["items"]:
            if old["catalog_id"] == self.catalog_id and (old["id"] != "obs24-lmtd-eg-bubble-pots-grey" or old["locations"] != [LOCATION]):
                raise ValueError("LMTD unreviewed prior item")
        if "business days within Egypt" not in http_get_text(BASE + "/faq"):
            raise ValueError("LMTD delivery scope changed")
        time.sleep(1.1)
        listing = http_get_text(LISTING)
        time.sleep(1.1)
        item = self.parse(listing, http_get_text(URL), utc_now_iso())
        if item is None:
            return []
        time.sleep(1.1)
        if not _image_live(item.image_url):
            raise ValueError("LMTD product image unavailable")
        return [item]
