"""Refresh two reviewed Gusto single-unit promotions; no adult products."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://sklep.gusto.pl"
LISTING = BASE + "/pl/promotions"
LOCATION = {"type": "country", "country_code": "PL", "country": "Poland"}
PROMO_CARD = ('class="product product_view-extended s-grid-3 product-main-wrap '
              'unit-price-info product_with-lowest-price"')
# Product ID -> stable product path, exact title, SKU, clean gallery image ID/name.
REVIEWED = {
    "171": ("/pl/p/Borowki-100g/171", "Borówki 100g", "BOR010",
            "1296", "tlo-borowki-1x1-2.jpg", "Borówki żelki 100 g"),
    "175": ("/pl/p/Koreczki-100g/175", "Koreczki 100g", "KOREK010",
            "1288", "tlo-koreczki-1x1.jpg", "Koreczki żelki 100 g"),
}


def _one(pattern, page):
    values = re.findall(pattern, page, re.S)
    if len(values) != 1:
        raise ValueError("Gusto missing or ambiguous field")
    return unescape(values[0]).strip()


def _money(value):
    m = re.fullmatch(r"([0-9]+),([0-9]{2})\s*zł", value)
    if not m:
        raise ValueError("Gusto malformed PLN price")
    return Decimal(".".join(m.groups()))


def _prices(card, detail=False):
    if detail:
        current = _money(_one(r'<em class="main-price color">([^<]+)</em>', card))
        regular = _money(_one(r'<em class="main-price color">[^<]+</em>\s*<del>([^<]+)</del>', card))
        low = _money(_one(r'<strong class="js__omnibus-price">([^<]+)</strong>', card))
    else:
        current = _money(_one(r'<p>\s*<em>([^<]+)</em>\s*</p>', card))
        regular = _money(_one(r'<p class="price__regular">\s*Cena regularna:\s*<del class="price__inactive">([^<]+)</del>', card))
        low = _money(_one(r'<strong class="js__omnibus-price-gross price__inactive">([^<]+)</strong>', card))
    return regular, current, low


class PlGustoAdapter:
    name = "pl_gusto"
    country = "PL"
    catalog_id = "gusto-pl-online-promotions"
    retailer = "Gusto"
    max_items = len(REVIEWED)

    @staticmethod
    def promo_cards(listing):
        """Map product ID -> promotion cards on the official listing."""
        cards = re.split(r'data-product-id="([0-9]+)"', listing)
        found = {}
        for i in range(1, len(cards), 2):
            if PROMO_CARD in cards[i+1][:400]:
                found.setdefault(cards[i], []).append(cards[i+1])
        if not found:
            # No recognisable promotion card at all: markup changed, keep prior items.
            raise ValueError("Gusto promotion listing unrecognised")
        return found

    def parse(self, listing, page, product_id, observed):
        path, title, sku, image_id, filename, label = REVIEWED[product_id]
        image = f"/environment/cache/images/productGfx_{image_id}_300_300/{filename}"
        matches = self.promo_cards(listing).get(product_id, [])
        if not matches:
            return None  # reviewed product left the promotion listing: promo ended
        if len(matches) != 1:
            raise ValueError("Gusto exact promotion membership uncertain")
        card = matches[0]
        if (_one(r'<span class="productname">([^<]+)</span>', card) != title
                or f'href="{path}"' not in card
                or _one(r'data-src-alt="([^"]+)"', card) != image
                or 'data-producer="Gusto"' not in card[:400]
                or '<form class="basket" action="/pl/basket/add/post" method="post">' not in card
                or '<span class="unit">szt.</span>' not in card
                or '<button class="addtobasket btn btn-red" type="submit"' not in card):
            raise ValueError("Gusto card identity, unit or availability changed")
        prices = _prices(card)
        if (_one(r'<meta property="og:title" content="([^"]+)"\s*/?>', page) != title
                or _one(r'<meta itemprop="sku" content="([^"]+)"\s*/?>', page) != sku
                or not re.search(r'itemprop="image"\s+href="' + re.escape(f"/userdata/public/gfx/{image_id}/{filename}") + r'"\s*/?>', page)):
            raise ValueError("Gusto detail identity or gallery changed")
        starts = list(re.finditer(r'<em class="main-price color">', page))
        if len(starts) != 1:
            raise ValueError("Gusto ambiguous detail price")
        section = page[starts[0].start():starts[0].start()+9500]
        if (_one(r'<meta itemprop="priceCurrency" content="([^"]+)"\s*/?>', section) != "PLN"
                or _prices(section, detail=True) != prices
                or _one(r'<span class="none" itemprop="price">([^<]+)</span>', section) != f"{prices[1]:.2f}"
                or _one(r'<link itemprop="availability" href="([^"]+)"\s*/?>', section) != "https://schema.org/InStock"
                or f'value="{product_id}" name="product_id"' not in section
                or '<button type="submit" class="addtobasket btn btn-red">' not in section):
            raise ValueError("Gusto stock, currency, unit or price mismatch")
        regular, promo, low = prices
        if not (regular >= low > promo > 0 and (low-promo)*100 >= low*5):
            return None
        return CrawledOffer(id="obs24-gusto-pl-"+sku.lower(), catalog_id=self.catalog_id,
                            retailer=self.retailer, country="PL", brand="Gusto", package_size="100 g",
                            product_name=label+" (online; dostawa dodatkowo)", normal_price=f"{low:.2f}",
                            promo_price=f"{promo:.2f}", currency="PLN", source_url=BASE+path,
                            image_url=BASE+image, observed_at=observed, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("Gusto catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PL.json").read_bytes())
        allowed = {"obs24-gusto-pl-"+row[2].lower() for row in REVIEWED.values()}
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in allowed or row["locations"] != [LOCATION]):
                raise ValueError("Gusto unreviewed prior item")
        listing = http_get_text(LISTING)
        listed = self.promo_cards(listing)
        offers = []
        for product_id, (path, *_) in REVIEWED.items():
            if product_id not in listed:
                continue  # promotion ended; no detail fetch needed
            time.sleep(1.1)
            item = self.parse(listing, http_get_text(BASE+path), product_id, utc_now_iso())
            if item:
                time.sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Gusto exact product image unavailable")
                offers.append(item)
        return offers
