"""Revalidate the reviewed Groszek DT city-local mango promotion."""
from __future__ import annotations

import json
import re
import time
from datetime import date
from zoneinfo import ZoneInfo
from datetime import datetime

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live
from .pl_dht import _one, _prices

BASE = "https://groszekdt.pl"
LISTING = BASE + "/pl/promotions"
SKU = "9599"
PATH = "/pl/p/MANGO-SZT/9599"
IMAGE = "/environment/cache/images/productGfx_9511_500_500/mango-szt.jpg"
LOCATION = {"type": "city", "country_code": "PL", "country": "Poland",
            "province_code": "geonames:858786", "province": "Lesser Poland",
            "city_code": "geonames:773569", "city": "Dąbrowa Tarnowska"}
MONTHS = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca",
          "lipca", "sierpnia", "września", "października", "listopada", "grudnia")


class PlGroszekdtAdapter:
    name = "pl_groszekdt"
    country = "PL"
    catalog_id = "groszekdt-pl-dabrowa-tarnowska-promotions"
    retailer = "Groszek DT"
    max_items = 1

    @staticmethod
    def matching_card(listing):
        if (f'<link rel="canonical" href="{LISTING}" />' not in listing
                or '<body class="shop_product_promo shop_product_list"' not in listing):
            raise ValueError("Groszek DT promotion listing identity uncertain")
        cards = re.split(r'data-product-id="([0-9]+)"', listing)
        matched = [cards[i + 1] for i in range(1, len(cards), 2)
                   if cards[i] == SKU and 'class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price"' in cards[i + 1][:400]]
        if len(matched) != 1:
            raise ValueError("Groszek DT exact promotion membership uncertain")
        return matched[0]

    def parse(self, listing, page, observed):
        card = self.matching_card(listing)
        if (_one(r'<span class="productname">([^<]+)</span>', card) != "MANGO SZT"
                or f'href="{PATH}"' not in card
                or _one(r'data-src="([^"]+)"', card) != IMAGE.replace("_500_500/", "_300_300/") + "?overlay=1"
                or '<form class="basket" action="/pl/basket/add/post" method="post">' not in card
                or '<span class="unit">szt.</span>' not in card
                or '<button class="addtobasket btn btn-red" type="submit"' not in card):
            raise ValueError("Groszek DT card identity or unit changed")
        prices = _prices(card)
        if (_one(r'<meta property="og:title" content="([^"]+)"\s*/?>', page) != "MANGO SZT"
                or _one(r'<meta property="og:image" content="([^"]+)"\s*/?>', page) != BASE + IMAGE):
            raise ValueError("Groszek DT product identity changed")
        starts = list(re.finditer(r'<em class="main-price color">', page))
        if len(starts) != 1:
            raise ValueError("Groszek DT detail price section uncertain")
        section = page[starts[0].start():starts[0].start()+3800]
        if (_one(r'<meta itemprop="priceCurrency" content="([^"]+)"\s*/?>', section) != "PLN"
                or _prices(section, detail=True) != prices
                or _one(r'<span class="none" itemprop="price">([^<]+)</span>', section) != f"{prices[1]:.2f}"
                or _one(r'<link itemprop="availability" href="([^"]+)"\s*/?>', section) != "https://schema.org/InStock"):
            raise ValueError("Groszek DT prices, currency or availability changed")
        regular, promo, low = prices
        if not (regular >= low > promo > 0 and (low-promo)*100 >= low*5):
            return None
        ends = re.findall(r'<p class="promo-time">\s*Promocja trwa do ([0-9]{1,2}) ([a-ząćęłńóśźż]+) ([0-9]{4})\s*</p>', section)
        valid_until = None
        if 'class="promo-time"' in section:
            if len(ends) != 1 or ends[0][1] not in MONTHS:
                raise ValueError("Groszek DT promotion end date uncertain")
            day, month, year = ends[0]
            end = date(int(year), MONTHS.index(month)+1, int(day))
            market_day = datetime.fromisoformat(observed.replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/Warsaw")).date()
            if end < market_day:
                return None
            valid_until = end.isoformat()
        return CrawledOffer(id="obs24-groszekdt-pl-"+SKU, catalog_id=self.catalog_id,
                            retailer=self.retailer, country="PL",
                            product_name="Mango (1 szt.; online, min. zamówienie 50 PLN; dostawa dodatkowo)",
                            normal_price=f"{low:.2f}", promo_price=f"{promo:.2f}", currency="PLN",
                            source_url=BASE+PATH, image_url=BASE+IMAGE, observed_at=observed,
                            locations=[LOCATION.copy()], valid_until=valid_until)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("Groszek DT catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PL.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] != "obs24-groszekdt-pl-"+SKU or row["locations"] != [LOCATION]):
                raise ValueError("Groszek DT unreviewed prior item")
        listing = http_get_text(LISTING)
        self.matching_card(listing)
        time.sleep(1.1)
        page = http_get_text(BASE+PATH)
        item = self.parse(listing, page, utc_now_iso())
        if item is None:
            return []
        time.sleep(1.1)
        if not _image_live(item.image_url):
            raise ValueError("Groszek DT exact product image unavailable")
        return [item]
