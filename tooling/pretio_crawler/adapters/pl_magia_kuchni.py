"""Refresh reviewed Magia Kuchni online promotions from exact retail price evidence."""
from __future__ import annotations

import json
import re
import time
from datetime import date
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://magiakuchni.com"
LISTING = BASE + "/#slider-promotions-999"
LOCATION = {"type": "country", "country_code": "PL", "country": "Poland"}
REVIEWED = {
    "733": ("/-panettone-tradizionale-babka-wloska-id-712",
            "Babka Panettone Tradycyjne na naturalnym zakwasie 1 kg Pan Ducale",
            "11341/Scatola_Panettone_Tradizionale-1000g-mk-.png"),
    "1988": ("/pl/p/Babka-Panettone-z-czekolada-na-naturalnym-zakwasie-1-kg-Pan-Ducale/1988",
             "Babka Panettone z czekoladą na naturalnym zakwasie 1 kg Pan Ducale",
             "11355/Babka-panettone-czekoladowa-Pan-Ducale-mk-.png"),
}
MONTHS = "stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października listopada grudnia".split()


def _one(values):
    if len(values) != 1:
        raise ValueError("Magia Kuchni missing or ambiguous field")
    return values[0]


def _money(text):
    m = re.fullmatch(r"([0-9]+),([0-9]{2})\s*zł", text.strip())
    if not m:
        raise ValueError("Magia Kuchni malformed gross price")
    return Decimal(".".join(m.groups()))


def _text(html):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


class PlMagiaKuchniAdapter:
    name = "pl_magia_kuchni"
    country = "PL"
    catalog_id = "magia-kuchni-pl-online-promotions"
    retailer = "Magia Kuchni"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, sku, today, observed):
        path, title, filename = REVIEWED[sku]
        image = BASE + "/userdata/public/gfx/" + filename
        tiles = re.findall(r"<product-tile\b([^>]*)>(.*?)</product-tile>", listing, re.S)
        cards = [(a, b) for a, b in tiles if f'product-id="{sku}"' in a
                 and 'list="roster-product-promotions-999"' in a]
        if not cards:
            return None
        attrs, body = _one(cards)
        if (f'name="{title}"' not in unescape(attrs) or 'producer="Pan Ducale"' not in attrs
                or 'currency="PLN"' not in attrs or f'href="{path}"' not in body):
            raise ValueError("Magia Kuchni listing identity changed")
        card = _text(body)
        promo = _money(_one(re.findall(r"Cena promocyjna\s+([0-9]+,[0-9]{2}\s*zł)", card)))
        regular = _money(_one(re.findall(r"Cena regularna:\s+([0-9]+,[0-9]{2}\s*zł)", card)))
        low = _money(_one(re.findall(r"Najniższa cena:\s+([0-9]+,[0-9]{2}\s*zł)", card)))
        if Decimal(_one(re.findall(r'\bprice="([0-9.]+)"', attrs))) != promo:
            raise ValueError("Magia Kuchni tile price mismatch")

        docs = [json.loads(s) for s in re.findall(r'<script\s+type="application/ld\+json"\s*>(.*?)</script>', detail, re.S)]
        docs = [d for d in docs if isinstance(d, dict) and d.get("@id") == path]
        if (_one([d["name"] for d in docs if "name" in d]) != title
                or _one([d["brand"]["name"] for d in docs if "brand" in d]) != "Pan Ducale"
                or _one([d["image"] for d in docs if "image" in d])[0] != image
                or _one([d["potentialAction"]["seller"]["name"] for d in docs if "potentialAction" in d]) != self.retailer):
            raise ValueError("Magia Kuchni product identity changed")
        offers = [d["offers"] for d in docs if isinstance(d.get("offers"), dict)
                  and d["offers"].get("@id") == path]
        if _one([o["availability"] for o in offers if "availability" in o]) != "https://schema.org/InStock":
            return None
        if not any(s.get("shippingDestination", {}).get("addressCountry") == "PL"
                   for o in offers for s in o.get("shippingDetails", [])):
            raise ValueError("Magia Kuchni Poland delivery unverified")
        price = _one([o for o in offers if "price" in o])
        if (price.get("priceCurrency") != "PLN" or price.get("valueAddedTaxIncluded") is not True
                or Decimal(str(price["price"])) != promo):
            raise ValueError("Magia Kuchni structured gross price mismatch")
        start = date.fromisoformat(price["validFrom"])
        end = date.fromisoformat(price["validThrough"])
        if price.get("priceValidUntil") != end.isoformat():
            raise ValueError("Magia Kuchni inconsistent campaign dates")
        if not start <= today <= end:
            return None
        gross = _one(re.findall(r'<h-tab-panel\s+name="price-gross-'+sku+r'"[^>]*>\s*<h-tab-panel[^>]*name="shop-current-currency-'+sku+r'"[^>]*>(.*?)</h-tab-panel>', detail, re.S))
        def field(cls):
            return _text(_one(re.findall(r'<span class="[^"]*\b'+cls+r'">([^<]+)</span>', gross)))
        if (_money(field("js__special-offer-price-value")) != promo
                or _money(field("js__price__value_inactive")) != low
                or "Najniższa cena z 30 dni przed obniżką:" not in gross
                or field("js__special-offer-duration-value") != f"Promocja trwa do {end.day} {MONTHS[end.month-1]} {end.year}"):
            raise ValueError("Magia Kuchni visible price or date mismatch")
        if not (regular >= low > promo > 0 and (low-promo)*100 >= low*5):
            return None
        return CrawledOffer(id=f"magia-kuchni-pl-{sku}", catalog_id=self.catalog_id,
                            retailer=self.retailer, country="PL", brand="Pan Ducale", package_size="1 kg",
                            product_name=title + " (online; dostawa dodatkowo)", normal_price=f"{low:.2f}",
                            promo_price=f"{promo:.2f}", currency="PLN", source_url=BASE+path,
                            image_url=image, observed_at=observed, locations=[LOCATION.copy()],
                            valid_from=start.isoformat(), valid_until=end.isoformat())

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        row = _one([r for r in catalog["items"] if r["id"] == self.catalog_id])
        if row.get("url") != LISTING or row.get("locations") != [LOCATION]:
            raise ValueError("Magia Kuchni catalog identity changed")
        listing = http_get_text(LISTING)
        result = []
        for sku, (path, *_) in REVIEWED.items():
            time.sleep(1.1)
            row = self.parse(listing, http_get_text(BASE+path), sku, today, utc_now_iso())
            if row:
                time.sleep(1.1)
                if not _image_live(row.image_url):
                    raise ValueError("Magia Kuchni product image unavailable")
                result.append(row)
        return result
