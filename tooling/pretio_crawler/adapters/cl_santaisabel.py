"""Refresh two reviewed Santa Isabel Chile online products from public PDPs."""
from __future__ import annotations

import json
import re
import time
import urllib.request

from ..models import CrawledOffer, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

REVIEWED = {
    "1790810": ("https://www.santaisabel.cl/toalla-abolengo-xl-100-mt/p", "2753",
                "7806500406389", "Toalla de Papel Abolengo XL 100 m", "Abolengo", "100 m",
                "https://santaisabel.vtexassets.com/arquivos/ids/598119-250-250/Toalla-de-Papel-Abolengo-XL-100-m.jpg"),
    "2093265": ("https://www.santaisabel.cl/papel-higienico-2093265/p", "45241",
                "7806500001287", "Papel Higiénico Confort Doble Hoja Rendiplus 60 m 4 un.", "Confort", "4 un. x 60 m",
                "https://santaisabel.vtexassets.com/arquivos/ids/628660-250-250/PAPEL-HIGIENICO.jpg"),
}
PRICE = re.compile(r'<div class="flex items-baseline text-neutral700 gap-2 md:gap-3 font-bold text-2xl lg:text-3xl mt-0">\$<!-- -->([0-9.]+)<span class="text-lg line-through text-grey-dark font-semibold text-2xl">\$<!-- -->([0-9.]+)</span></div>')


def _page(url):
    with urllib.request.urlopen(url, timeout=15) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Santa Isabel product redirected")
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Santa Isabel page too large")
    return raw.decode("utf-8")


class ClSantaIsabelAdapter:
    name = "cl_santaisabel"
    country = "CL"
    retailer = "Santa Isabel"
    catalog_id = "santaisabel-country-cl"
    max_items = len(REVIEWED)

    def parse(self, page, key, locations, observed):
        url, sku, gtin, title, brand, size, image_base = REVIEWED[key]
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
            parsed = json.loads(raw)
            products.extend(p for p in (parsed if isinstance(parsed, list) else [parsed])
                            if isinstance(p, dict) and p.get("@type") == "Product")
        if len(products) != 1:
            raise ValueError("Santa Isabel product identity ambiguous")
        p = products[0]
        if (p.get("@id") != url or p.get("url") != url or p.get("sku") != sku
                or p.get("gtin") != gtin or p.get("name") != title
                or p.get("brand", {}).get("name") != brand):
            raise ValueError("Santa Isabel product identity changed")
        images = p.get("image")
        if not isinstance(images, list) or not images or not re.fullmatch(re.escape(image_base)+r"(?:\?v=\d+)?", images[0]):
            raise ValueError("Santa Isabel product image changed")
        offer = p.get("offers", {})
        if (offer.get("@type") != "Offer" or offer.get("url") != url or offer.get("priceCurrency") != "CLP"
                or offer.get("itemCondition") != "https://schema.org/NewCondition"):
            raise ValueError("Santa Isabel offer identity changed")
        if offer.get("availability") == "https://schema.org/OutOfStock":
            return None
        if offer.get("availability") != "https://schema.org/InStock":
            raise ValueError("Santa Isabel stock unverified")
        promo = offer.get("price")
        specs = offer.get("priceSpecification", [])
        old_prices = [x.get("price") for x in specs if x.get("priceType") == "https://schema.org/StrikethroughPrice"
                      and x.get("priceCurrency") == "CLP"]
        if not old_prices:
            return None
        if len(old_prices) != 1 or type(promo) is not int or type(old_prices[0]) is not int:
            raise ValueError("Santa Isabel price invalid")
        normal = old_prices[0]
        if promo <= 0 or normal <= promo or 100 * (normal-promo) < 5 * normal:
            return None
        pairs = set(PRICE.findall(page))
        if len(pairs) != 1 or tuple(int(x.replace(".", "")) for x in next(iter(pairs))) != (promo, normal):
            raise ValueError("Santa Isabel display price disagrees with structured data")
        return CrawledOffer(id="obs24-santaisabel-cl-"+key, catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country, currency="CLP",
                            product_name=title+" (online; verifica disponibilidad local)", brand=brand,
                            package_size=size, normal_price=str(normal), promo_price=str(promo),
                            source_url=url, image_url=images[0], observed_at=observed, locations=locations)

    def fetch(self, root, today):
        locations = canonical_country_location(root, self.country)
        catalog = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        entries = [x for x in catalog["items"] if x["id"] == self.catalog_id]
        if len(entries) != 1 or entries[0]["url"] != "https://www.santaisabel.cl/santas-ofertas" or entries[0]["locations"] != locations:
            raise ValueError("Santa Isabel catalog scope changed")
        offers = []
        for i, key in enumerate(REVIEWED):
            if i:
                time.sleep(1)  # Retailer robots.txt crawl delay.
            row = self.parse(_page(REVIEWED[key][0]), key, locations, utc_now_iso())
            if row is not None:
                if not _image_live(row.image_url):
                    raise ValueError("Santa Isabel image unavailable")
                offers.append(row)
        return offers
