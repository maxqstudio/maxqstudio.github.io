"""Revalidate the three exact DOK online promotions in Pozzuoli (CAP 80078)."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import Decimal
from html import unescape
from time import sleep

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://nonpesa.it"
LISTING = BASE + "/offerte"
LOCATION = {"type": "city", "country_code": "IT", "country": "Italy",
            "province_code": "geonames:3181042", "province": "Campania",
            "city_code": "geonames:3169984", "city": "Pozzuoli"}
REVIEWED = {
    "38025": ("8005110080081", "Mutti Passata di Pomodoro 800 g", "Mutti", "800 g", "mutti-passata-di-pomodoro-800-g"),
    "46464": ("8002411504032", "Pizzoli Patate a pasta gialla 2 Kg", "Pizzoli", "2 kg", "pizzoli-patate-a-pasta-gialla-2-kg"),
    "38141": ("8001440001390", "Valfrutta cannellini 360 g", "Valfrutta", "360 g", "valfrutta-cannellini-360-g"),
}


def _one(pattern, text):
    matches = re.findall(pattern, text, re.S)
    if len(matches) != 1:
        raise ValueError("NonPesa ambiguous or missing field")
    return matches[0]


def _money(value):
    m = re.fullmatch(r"€([0-9]+),([0-9]{2})", unescape(value).strip())
    if not m:
        raise ValueError("NonPesa invalid EUR price")
    return Decimal(".".join(m.groups()))


def _location(page):
    if (page.count('Pozzuoli, 80078</span>') != 1
            or page.count("showTimeSlotsModal('0010','home_dely')") != 1
            or '>a domicilio</span>' not in page):
        raise ValueError("NonPesa delivery region/store changed")


def _end(value, today):
    day, month = map(int, value.split("/"))
    year = today.year + int(today.month == 12 and month == 1)
    end = date(year, month, day)
    if end > today + timedelta(days=60):
        raise ValueError("NonPesa implausible campaign end")
    return end


class ItNonpesaAdapter:
    name = "it_nonpesa"
    country = "IT"
    catalog_id = "nonpesa-it-pozzuoli-offerte"
    retailer = "NonPesa.it (Supermercati Dok)"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, sku, today, observed):
        ean, title, brand, size, slug = REVIEWED[sku]
        url = BASE + "/prodotto/" + slug
        image = BASE + "/public/uploads/prodotti/img/" + ean + "_0.jpg"
        _location(listing)
        _location(detail)
        cards = re.split(r'<div class="pp-([0-9]+) pprod[^"]*" data-pid="\1">', listing)
        matches = [cards[i+1] for i in range(1, len(cards), 2) if cards[i] == sku]
        if len(matches) != 1:
            raise ValueError("NonPesa exact promotion membership uncertain")
        card = matches[0]
        if (f'href="{url}"' not in card or f'alt="{title}"' not in card
                or _one(r'data-src="([^"]+)"', card) != image
                or f'name="id" value="{sku}"' not in card):
            raise ValueError("NonPesa card identity changed")
        normal = _money(_one(r'<del class="fw-600 opacity-50 mr-1">([^<]+)</del>', card))
        promo = _money(_one(r'<span class="fw-700 text-primary">([^<]+)</span>', card))
        day_month = _one(r'fino al (\d{2}/\d{2})', card)
        if ('discount-info' not in card
                or unescape(_one(r'<meta property="og:title" content="([^"]+)"', detail)) != title + " | NonPesa.it - Spesa Online"
                or _one(r'<meta property="og:url" content="([^"]+)"', detail) != url
                or _one(r'<meta property="og:image" content="([^"]+)"', detail) != image
                or _one(r'<span itemprop="priceCurrency" content="([^"]+)"', detail) != "EUR"
                or _money(_one(r'<del class="fs-20 opacity-60 mr-1">(.*?)</del>', detail)) != normal
                or _one(r'<span class="text-primary">fino al (\d{2}/\d{2})</span>', detail) != day_month):
            raise ValueError("NonPesa detail price, product or date changed")
        raw, shown = _one(r'<span itemprop="price" content="([^"]+)">([^<]+)</span>', detail)
        if _money(raw) != promo or _money(shown) != promo:
            raise ValueError("NonPesa detail price mismatch")
        if _one(r'<link itemprop="availability" href="([^"]+)"', detail) != "https://schema.org/InStock":
            raise ValueError("NonPesa stock uncertain")
        end = _end(day_month, today)
        if end < today or not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
            return None
        if f'name="id" value="{sku}"' not in detail:
            raise ValueError("NonPesa product is not purchasable")
        return CrawledOffer(id="nonpesa-it-"+sku+"-"+end.strftime("%Y%m%d"),
                            catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=title.replace("2 Kg","2 kg") + " (online CAP 80078, min. 30 EUR; consegna extra)",
                            normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="EUR",
                            image_url=image, source_url=url, observed_at=observed, locations=[LOCATION.copy()],
                            brand=brand, package_size=size, barcode=ean, valid_until=end.isoformat())

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("NonPesa catalog URL or scope changed")
        feed = json.loads((root / "pretio/promos/highlights/global/IT.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (not re.fullmatch(r"nonpesa-it-(?:"+"|".join(REVIEWED)+r")-\d{8}", row["id"])
                    or row["locations"] != [LOCATION]):
                raise ValueError("NonPesa unreviewed prior item")
        listing = http_get_text(LISTING)
        _location(listing)
        offers = []
        for sku, (_,_,_,_,slug) in REVIEWED.items():
            sleep(1.1)
            item = self.parse(listing, http_get_text(BASE+"/prodotto/"+slug), sku, today, utc_now_iso())
            if item is None:
                # Don't replace a partial group and accidentally drop existing valid offers.
                raise ValueError("NonPesa reviewed offer no longer qualifies; manual reconciliation needed")
            sleep(1.1)
            if not _image_live(item.image_url):
                raise ValueError("NonPesa exact image unavailable")
            offers.append(item)
        return offers
