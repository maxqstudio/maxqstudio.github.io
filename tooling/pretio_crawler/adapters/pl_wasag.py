"""Revalidate two reviewed variable-weight Wasąg online offers."""
from __future__ import annotations

import json
import re
import time

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live
from .pl_uchowanca import _money, _one, _prices

BASE = "https://wedliny-ekologiczne.pl"
LISTING = BASE + "/pl/promotions"
LOCATION = {"type": "country", "country_code": "PL", "country": "Poland"}
# Path, exact title, retail SKU, stock ID, approved individual photo, package.
REVIEWED = {
    "246": ("/pl/p/Boczek-wedzony-EKO-ok.-1-kg/246", "Boczek wędzony EKO ok. 1 kg",
            "03475", "292", "/environment/cache/images/productGfx_1603_500_500/Boczek-wedzony-EKO-ok.-1-kg---1.jpg", "ok. 1 kg"),
    "360": ("/pl/p/Boczek-wedzony-eko-ok.-350-g/360", "Boczek wędzony eko ok. 350 g",
            "01080", "456", "/environment/cache/images/productGfx_1602_500_500/Boczek-wedzony-eko-ok.-0%2C35-kg---1.jpg", "ok. 350 g"),
}


class PlWasagAdapter:
    name = "pl_wasag"
    country = "PL"
    catalog_id = "wasag-pl-online-promotions"
    retailer = "Wasąg"
    max_items = len(REVIEWED)

    def parse(self, listing, page, sku, observed):
        path, title, retail_sku, stock, image, size = REVIEWED[sku]
        cards = re.split(r'data-product-id="([0-9]+)"', listing)
        matches = [cards[i+1] for i in range(1, len(cards), 2)
                   if cards[i] == sku and 'class="product center row"' in cards[i+1][:400]]
        if len(matches) != 1:
            raise ValueError("Wasąg promotion membership uncertain")
        card = matches[0]
        if (_one(r'<span class="productname">([^<]+)</span>', card) != title
                or f'href="{path}"' not in card
                or _one(r'data-src="([^"]+)"', card) != image + "?overlay=1"
                or f'value="{stock}" name="stock_id"' not in card
                or '<span class="unit">szt.</span>' not in card
                or '<button class="addtobasket btn btn-red" type="submit"' not in card):
            raise ValueError("Wasąg card identity or availability changed")
        regular, promo, low = _prices(card)
        if (_one(r'<meta property="og:title" content="([^"]+)"\s*/?>', page) != title
                or _one(r'<meta property="og:image" content="([^"]+)"\s*/?>', page) != BASE+image
                or _one(r'<meta itemprop="sku" content="([^"]+)"\s*/?>', page) != retail_sku
                or not re.search(r'Wysyłka w:</span>\s*<span class="second">10 dni</span>', page)):
            raise ValueError("Wasąg product identity/shipping changed")
        offers = re.split(r'<div class="bottomborder row" itemprop="offers" itemscope itemtype="https://schema.org/Offer">', page)
        if len(offers) != 2:
            raise ValueError("Wasąg detail offer ambiguous")
        section = offers[1].split('</form>', 1)[0]
        if (_one(r'<link itemprop="url" href="([^"]+)">', section) != BASE+path
                or _one(r'<meta itemprop="priceCurrency" content="([^"]+)">', section) != "PLN"
                or _money(_one(r'<em class="main-price color">([^<]+)</em>', section)) != promo
                or _money(_one(r'<del>([^<]+)</del>', section)) != regular
                or _money(_one(r'Najniższa cena z 30 dni przed tą promocją:\s*<strong class="js__omnibus-price">([^<]+)</strong>', section)) != low
                or _one(r'<span class="none" itemprop="price">([^<]+)</span>', section) != f"{promo:.2f}"):
            raise ValueError("Wasąg listing and detail pricing disagree")
        if (_one(r'<link itemprop="availability" href="([^"]+)"\s*/?>', section) != "https://schema.org/InStock"
                or f'value="{stock}" name="stock_id"' not in section
                or f'value="{sku}" name="product_id"' not in section
                or '<span class="unit">szt.</span>' not in section
                or '<button type="submit" class="addtobasket btn btn-red">' not in section):
            return None
        if not (regular >= low > promo > 0 and (low-promo)*100 >= low*5):
            return None
        return CrawledOffer(id="obs24-wasag-pl-"+sku, catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name=f"Boczek wędzony EKO {size} (online; do 10 dni; cena wg wagi)",
                            normal_price=f"{low:.2f}", promo_price=f"{promo:.2f}", currency="PLN",
                            source_url=BASE+path, image_url=BASE+image, observed_at=observed,
                            locations=[LOCATION.copy()], brand=self.retailer, package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != [LOCATION]:
            raise ValueError("Wasąg catalog scope changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PL.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in {
                    "obs24-wasag-pl-"+sku for sku in REVIEWED} or row["locations"] != [LOCATION]):
                raise ValueError("Wasąg unreviewed prior item")
        listing = http_get_text(LISTING)
        offers = []
        for sku, (path, _, _, _, _, _) in REVIEWED.items():
            time.sleep(1.1)
            offer = self.parse(listing, http_get_text(BASE+path), sku, utc_now_iso())
            if offer:
                time.sleep(1.1)
                if not _image_live(offer.image_url):
                    raise ValueError("Wasąg reviewed image unavailable")
                offers.append(offer)
        return offers
