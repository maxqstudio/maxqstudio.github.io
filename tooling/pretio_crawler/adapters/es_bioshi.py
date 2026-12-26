"""Bioshi Spanish online offers, explicit prior 30-day low and in-stock EUR."""
from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..models import CrawledOffer, canonical_country_location, http_get_text, truncate_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://bioshi.es"
URL = BASE + "/es/products?promocja=1"
# Preserve existing public IDs for previously managed offers.
LEGACY_IDS = {"99313": "obs24-bioshi-es-tola-almonds-99313",
              "101494": "obs24-bioshi-es-terrasana-shoyu",
              "48709": "obs24-bioshi-es-super-fudgio-strawberry"}
PATH = re.compile(r"/es/products/[a-z0-9-]+-(\d+)")
HISTORY = re.compile(r'<p class="price-history">Precio más bajo en los 30 días anteriores a la rebaja:\s*<span>([0-9]+,[0-9]{2})\s*€</span></p>')
PRICE = re.compile(r'<div class="price pdp-price">([0-9]+,[0-9]{2})\s*€')
IMAGE = re.compile(r"https://storage\.googleapis\.com/bioshi-sklep-zdjecia/(?:w/\d+/)?hpeciai/[a-f0-9]+/[A-Za-z0-9_-]+-(\d+)_1\.(?:png|jpe?g)(?:\.webp)?")


class EsBioshiAdapter:
    name = "es_bioshi"
    country = "ES"
    catalog_id = "bioshi-es-ofertas"
    retailer = "Bioshi"
    max_items = 16

    def product_urls(self, page):
        paths = dict.fromkeys(re.findall(r'href="(/es/products/[^"]+)"', page))
        return [BASE + path for path in paths if PATH.fullmatch(path)][:self.max_items]

    def parse_product(self, page, url, locations, observed_at):
        match = PATH.fullmatch(url.removeprefix(BASE))
        if not url.startswith(BASE + "/") or not match:
            return None
        sku = match[1]
        raw_page = page
        page = html.unescape(page)
        history = HISTORY.findall(page)
        prices = PRICE.findall(page)
        if len(history) != 1 or len(prices) != 1:
            return None
        if "Compras una vez. Sin pedidos periódicos." not in page:
            return None
        if not re.search(r'data-action="add-detail" data-id="' + sku + r'"', page):
            return None
        try:
            docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', raw_page, re.S)]
            products = [d for d in docs if isinstance(d, dict) and d.get("@type") == "Product"]
            if len(products) != 1:
                return None
            p = products[0]
            offer = p["offers"]
            normal = Decimal(history[0].replace(",", "."))
            promo = Decimal(prices[0].replace(",", "."))
            if (p["sku"] != sku or offer["@type"] != "Offer" or offer["priceCurrency"] != "EUR"
                or offer["availability"] != "https://schema.org/InStock" or offer["url"] != url
                or offer["shippingDetails"]["shippingDestination"]["addressCountry"] != "ES"
                or Decimal(str(offer["price"])) != promo or promo <= 0
                or normal <= promo or 100 * (normal - promo) < 5 * normal):
                return None
            image = IMAGE.fullmatch(p["image"])
            if not image or image[1] != sku or not isinstance(p["name"], str) or not p["name"].strip():
                return None
        except (ValueError, KeyError, TypeError, ArithmeticError):
            return None
        note = " (online; prior 30-day low)"
        return CrawledOffer(
            id=LEGACY_IDS.get(sku, f"obs24-bioshi-es-{sku}"), catalog_id=self.catalog_id, retailer=self.retailer,
            country=self.country, currency="EUR", product_name=truncate_text(p["name"], 120-len(note))+note,
            normal_price=str(normal), promo_price=str(promo), image_url=p["image"], source_url=url,
            observed_at=observed_at, locations=locations,
        )

    def confirmed_ineligible(self, page, url):
        """Only exact product evidence can justify retiring a prior offer."""
        match = PATH.fullmatch(url.removeprefix(BASE))
        if not url.startswith(BASE + "/") or not match:
            return False
        try:
            docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
            products = [d for d in docs if isinstance(d, dict) and d.get("@type") == "Product"]
            if len(products) != 1:
                return False
            p = products[0]
            offer = p["offers"]
            if (p["sku"] != match[1] or offer["@type"] != "Offer" or offer["url"] != url
                    or offer["priceCurrency"] != "EUR"
                    or offer["shippingDetails"]["shippingDestination"]["addressCountry"] != "ES"):
                return False
            if offer["availability"] == "https://schema.org/OutOfStock":
                return True
            if offer["availability"] != "https://schema.org/InStock":
                return False
            page = html.unescape(page)
            history, prices = HISTORY.findall(page), PRICE.findall(page)
            if len(history) != 1 or len(prices) != 1:
                return False
            normal, promo = (Decimal(x.replace(",", ".")) for x in (history[0], prices[0]))
            return promo > 0 and Decimal(str(offer["price"])) == promo and (
                normal <= promo or 100 * (normal - promo) < 5 * normal)
        except (ValueError, KeyError, TypeError, ArithmeticError):
            return False

    def fetch(self, root: Path, today: date):
        locations = canonical_country_location(root, self.country)
        feed_path = root / "pretio/promos/highlights/global/ES.json"
        prior = {}
        if feed_path.exists():
            for row in json.loads(feed_path.read_bytes())["items"]:
                if row["catalog_id"] != self.catalog_id:
                    continue
                url = row["source_url"]
                match = PATH.fullmatch(url.removeprefix(BASE))
                if (not url.startswith(BASE + "/") or not match
                        or row["locations"] != locations or row["retailer"] != self.retailer
                        or row["id"] != LEGACY_IDS.get(match[1], f"obs24-bioshi-es-{match[1]}")
                        or match[1] in prior):
                    raise ValueError("Bioshi prior product identity mismatch")
                prior[match[1]] = url
        if len(prior) > self.max_items:
            raise ValueError("Bioshi prior offers exceed adapter bound")
        # Product listing order changes; always recheck published SKUs first.
        queue = dict(prior)
        for url in self.product_urls(http_get_text(URL)):
            sku = PATH.fullmatch(url.removeprefix(BASE))[1]
            queue.setdefault(sku, url)
        observed_at = utc_now_iso()

        def fetch_one(task):
            sku, url = task
            try:
                page = http_get_text(url)
                offer = self.parse_product(page, url, locations, observed_at)
                if offer and _image_live(offer.image_url):
                    return offer
                if sku in prior and not (offer is None and self.confirmed_ineligible(page, url)):
                    raise ValueError("Bioshi prior product could not be verified")
                return None
            except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
                if sku in prior:
                    raise
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            return [o for o in pool.map(fetch_one, list(queue.items())[:self.max_items]) if o]
