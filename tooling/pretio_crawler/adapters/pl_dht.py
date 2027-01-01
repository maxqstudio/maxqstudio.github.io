"""Revalidate two exact reviewed Warsaw DHT Online offers."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://dhtonline.pl"
LISTING = BASE + "/pl/promotions"
LOCATION = {"type":"city", "country_code":"PL", "country":"Poland",
            "province_code":"geonames:858787", "province":"Mazovia",
            "city_code":"geonames:756135", "city":"Warsaw"}
# Reviewed single-unit products: path, exact title, image, display name.
REVIEWED = {
    "8635": ("/pl/p/-Aviko-CHURROS-300-g/8635", "Aviko CHURROS 300 g",
             "/environment/cache/images/productGfx_11052_500_500/aviko-min.jpg", "Aviko Churros 300 g"),
    "11370": ("/pl/p/-Aviko-Frytki-z-batatow-450-g/11370", "Aviko Frytki z batatów 450 g",
              "/environment/cache/images/productGfx_14138_500_500/Aviko_Frytki_z_batatow_450_g_1000_1000_1_72.png",
              "Aviko Sweet Potato Fries 450 g"),
}


def _one(pattern, page):
    values = re.findall(pattern, page, re.S)
    if len(values) != 1:
        raise ValueError("DHT Online missing or ambiguous field")
    return unescape(values[0]).strip()


def _money(value):
    match = re.fullmatch(r"([0-9]+),([0-9]{2})\s*zł", value)
    if not match:
        raise ValueError("DHT Online malformed PLN price")
    return Decimal(".".join(match.groups()))


def _prices(section, detail=False):
    current = _money(_one(r'<em class="main-price color">([^<]+)</em>' if detail else
                          r'<p>\s*<em(?: class="color")?>([^<]+)</em>\s*</p>', section))
    regular = _money(_one(r'<p class="price__regular">\s*Cena regularna:\s*<del class="price__inactive">([^<]+)</del>', section))
    low = _money(_one(r'<strong class="(?:js__omnibus-price-gross )?price__inactive">([^<]+)</strong>', section))
    return regular, current, low


class PlDhtAdapter:
    name = "pl_dht"
    country = "PL"
    catalog_id = "dht-online-pl-warsaw-promotions"
    retailer = "DHT Online"
    max_items = len(REVIEWED)

    @staticmethod
    def empty_listing(listing):
        """Recognise the retailer's explicit empty promotions page, not a broken response."""
        markers = (
            '<link rel="canonical" href="' + LISTING + '" />',
            '<body class="shop_product_promo shop_product_list">',
        )
        return (all(marker in listing for marker in markers)
                and len(re.findall(r'<div class="alert-info alert">\s*<p>Nie znaleziono produktów spełniających podane kryteria\.</p>\s*</div>', listing)) == 1
                and not re.search(r'data-product-id="[0-9]+"|href="/pl/promotions/[0-9]+"', listing))

    def parse(self, listing, page, sku, observed):
        path, title, image, label = REVIEWED[sku]
        if self.empty_listing(listing):
            return None
        cards = re.split(r'data-product-id="([0-9]+)"', listing)
        matches = [cards[i + 1] for i in range(1, len(cards), 2) if cards[i] == sku and 'class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price"' in cards[i + 1][:400]]
        if len(matches) != 1:
            raise ValueError("DHT Online exact promotion membership uncertain")
        card = matches[0]
        if (_one(r'<span class="productname">([^<]+)</span>', card) != title
                or f'href="{path}"' not in card
                or _one(r'data-src="([^"]+)"', card) != image.replace("_500_500/", "_300_300/") + "?overlay=1"
                or not re.search(r'<form class="basket(?: basket-box )?" action="/pl/basket/add/post" method="post">', card)
                or '<span class="unit">szt.</span>' not in card
                or '<button class="addtobasket btn btn-red" type="submit"' not in card):
            raise ValueError("DHT Online card identity or unit changed")
        prices = _prices(card)
        if (_one(r'<meta property="og:title" content="([^"]+)"\s*/?>', page) != title
                or _one(r'<meta property="og:image" content="([^"]+)"\s*/?>', page) != BASE + image):
            raise ValueError("DHT Online product identity changed")
        starts = list(re.finditer(r'<em class="main-price color">', page))
        if len(starts) != 1:
            raise ValueError("DHT Online detail price section uncertain")
        section = page[starts[0].start():starts[0].start()+3200]
        if (_one(r'<meta itemprop="priceCurrency" content="([^"]+)"\s*/?>', section) != "PLN"
                or _prices(section, detail=True) != prices
                or _one(r'<span class="none" itemprop="price">([^<]+)</span>', section) != f"{prices[1]:.2f}"):
            raise ValueError("DHT Online current and regular prices disagree")
        availability = _one(r'<link itemprop="availability" href="([^"]+)"\s*/?>', section)
        if availability != "https://schema.org/InStock":
            raise ValueError("DHT Online stock uncertain")
        regular, promo, low = prices
        # Polish price-reduction claims must use the pre-promotion 30-day low.
        # Do not publish zero/under-5% savings or an ambiguous reference.
        if not (regular >= low > promo > 0 and (low-promo)*100 >= low*5):
            return None
        return CrawledOffer(id="obs24-dht-pl-"+sku, catalog_id=self.catalog_id,
                            retailer=self.retailer, country="PL", product_name=f"{label} (online, Warsaw pickup; 30-day low {low:.2f} PLN)",
                            normal_price=f"{low:.2f}", promo_price=f"{promo:.2f}", currency="PLN",
                            source_url=BASE+path, image_url=BASE+image, observed_at=observed, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("DHT Online catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PL.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in {"obs24-dht-pl-"+sku for sku in REVIEWED}
                    or row["locations"] != [LOCATION]):
                raise ValueError("DHT Online unreviewed prior item")
        # Retailer's robots crawl-delay and request-rate: no parallel calls.
        listing = http_get_text(LISTING)
        if self.empty_listing(listing):
            return []
        offers = []
        for sku, (path, _, _, _) in REVIEWED.items():
            time.sleep(1.1)
            page = http_get_text(BASE+path)
            item = self.parse(listing, page, sku, utc_now_iso())
            if item:
                time.sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("DHT Online exact product image unavailable")
                offers.append(item)
        return offers
