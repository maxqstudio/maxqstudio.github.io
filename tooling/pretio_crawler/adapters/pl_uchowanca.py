"""Revalidate two exact reviewed Bielsko-Biała Euro Sklep offers."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://sklep.uchowanca.pl"
LISTING = BASE + "/pl/promotions"
LOCATION = {"type":"city", "country_code":"PL", "country":"Poland",
            "province_code":"geonames:3337497", "province":"Silesia",
            "city_code":"geonames:3103402", "city":"Bielsko-Biala"}
# Reviewed single-unit products: path, exact title, GTIN, image, display name.
REVIEWED = {
    "42487": ("/pl/p/Dr.-Gerard-Pryncykostka-wafelki-z-kremem-white-110-g/42487",
              "Dr. Gerard Pryncykostka wafelki z kremem white 110 g", "5907471422490",
              "/environment/cache/images/productGfx_38167_500_500/zdjecie_glowne.jpg", "Dr. Gerard Pryncykostka white cream wafers 110 g"),
    "2266": ("/pl/p/Kinder-Delice-Kakaowy-biszkopt-z-mlecznym-nadzieniem-39-g/2266",
             "Kinder Délice - Kakaowy biszkopt z mlecznym nadzieniem - 39 g", "8000500267035",
             "/environment/cache/images/productGfx_41343_500_500/zdjecie_glowne.jpg", "Kinder Délice 39 g"),
    "43075": ("/pl/p/Hellmanns-sos-majonezowy-garlic-250-ml/43075",
              "Hellmann's sos majonezowy garlic 250 ml", "8712566175086",
              "/environment/cache/images/productGfx_37629_500_500/Hellmanns---Majonez-smakowy-Roasted-Garlic---250-ml.png",
              "Hellmann’s Roasted Garlic Mayonnaise 250 ml"),
}


def _one(pattern, page):
    values = re.findall(pattern, page, re.S)
    if len(values) != 1:
        raise ValueError("Euro Sklep missing or ambiguous field")
    return unescape(values[0]).strip()


def _money(value):
    match = re.fullmatch(r"([0-9]+),([0-9]{2})\s*zł", value)
    if not match:
        raise ValueError("Euro Sklep malformed PLN price")
    return Decimal(".".join(match.groups()))


def _prices(section, detail=False):
    current = _money(_one(r'<em class="main-price color">([^<]+)</em>' if detail else
                          r'<p>\s*<em(?: class="color")?>([^<]+)</em>\s*</p>', section))
    regular = _money(_one(r'<p class="price__regular">\s*Cena regularna:\s*<del class="price__inactive">([^<]+)</del>', section))
    low = _money(_one(r'<strong class="(?:js__omnibus-price-gross )?price__inactive">([^<]+)</strong>', section))
    return regular, current, low


class PlUchowancaAdapter:
    name = "pl_uchowanca"
    country = "PL"
    catalog_id = "euro-sklep-uchowanca-pl-bielsko-promotions"
    retailer = "Euro Sklep u Chowańca"
    max_items = len(REVIEWED)

    @staticmethod
    def _cards(listing, sku):
        cards = re.split(r'data-product-id="([0-9]+)"', listing)
        return [cards[i + 1] for i in range(1, len(cards), 2) if cards[i] == sku and 'class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price"' in cards[i + 1][:400]]

    def promotion_pages(self):
        # Promotions move between pages. Follow only exact numeric links
        # advertised by the official listing, with a bounded request budget.
        pending = {1}
        seen = set()
        found = {}
        advertised = {1}
        while pending and len(seen) < 10 and len(found) < len(REVIEWED):
            number = min(pending)
            pending.remove(number)
            if seen:
                time.sleep(1.1)
            url = LISTING if number == 1 else f"{LISTING}/{number}"
            listing = http_get_text(url)
            if (f'<link rel="canonical" href="{url}" />' not in listing
                    or '<body class="shop_product_promo shop_product_list">' not in listing
                    or 'class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price"' not in listing):
                raise ValueError("Euro Sklep promotion page unrecognised")
            seen.add(number)
            for sku in REVIEWED:
                matches = self._cards(listing, sku)
                if len(matches) > 1 or (matches and sku in found):
                    raise ValueError("Euro Sklep exact promotion membership ambiguous")
                if matches:
                    found[sku] = listing
            for link in re.findall(r'href="/pl/promotions/([1-9][0-9]?)"', listing):
                page = int(link)
                if page > 10:
                    raise ValueError("Euro Sklep promotion page budget exceeded")
                advertised.add(page)
                if page not in seen:
                    pending.add(page)
        # Only treat missing SKUs as ended if every advertised page was checked
        # and the page numbers form a complete, bounded contiguous range.
        if set(found) != set(REVIEWED):
            if (pending or seen != advertised or seen != set(range(1, max(seen)+1))):
                raise ValueError("Euro Sklep exact promotion membership uncertain")
        return found

    def parse(self, listing, page, sku, observed):
        path, title, gtin, image, label = REVIEWED[sku]
        matches = self._cards(listing, sku)
        if len(matches) != 1:
            raise ValueError("Euro Sklep exact promotion membership uncertain")
        card = matches[0]
        if (_one(r'<span class="productname">([^<]+)</span>', card) != title
                or f'href="{path}"' not in card
                or _one(r'data-src="([^"]+)"', card) != image.replace("_500_500/", "_300_300/") + "?overlay=1"
                or not re.search(r'<form class="basket(?: basket-box )?" action="/pl/basket/add/post" method="post">', card)
                or '<span class="unit">szt.</span>' not in card
                or '<button class="addtobasket btn btn-red" type="submit"' not in card):
            raise ValueError("Euro Sklep card identity or unit changed")
        prices = _prices(card)
        if (_one(r'<meta property="og:title" content="([^"]+)"\s*/?>', page) != title
                or _one(r'<meta property="og:image" content="([^"]+)"\s*/?>', page) != BASE + image
                or _one(r'<meta itemprop="sku" content="([^"]+)"\s*/?>', page) != gtin):
            raise ValueError("Euro Sklep product identity changed")
        starts = list(re.finditer(r'<em class="main-price color">', page))
        if len(starts) != 1:
            raise ValueError("Euro Sklep detail price section uncertain")
        section = page[starts[0].start():starts[0].start()+3200]
        if (_one(r'<meta itemprop="priceCurrency" content="([^"]+)"\s*/?>', section) != "PLN"
                or _prices(section, detail=True) != prices
                or _one(r'<span class="none" itemprop="price">([^<]+)</span>', section) != f"{prices[1]:.2f}"):
            raise ValueError("Euro Sklep current and regular prices disagree")
        availability = _one(r'<link itemprop="availability" href="([^"]+)"\s*/?>', section)
        if availability != "https://schema.org/InStock":
            raise ValueError("Euro Sklep stock uncertain")
        regular, promo, low = prices
        # Polish price-reduction claims must use the pre-promotion 30-day low.
        # Do not publish zero/under-5% savings or an ambiguous reference.
        if not (regular >= low > promo > 0 and (low-promo)*100 >= low*5):
            return None
        return CrawledOffer(id="obs24-uchowanca-pl-"+sku, catalog_id=self.catalog_id,
                            retailer=self.retailer, country="PL", product_name=f"{label} (online, Bielsko-Biała; 30-day low {low:.2f} PLN)",
                            normal_price=f"{low:.2f}", promo_price=f"{promo:.2f}", currency="PLN",
                            source_url=BASE+path, image_url=BASE+image, observed_at=observed, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("Euro Sklep catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PL.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in {"obs24-uchowanca-pl-"+sku for sku in REVIEWED}
                    or row["locations"] != [LOCATION]):
                raise ValueError("Euro Sklep unreviewed prior item")
        # Retailer's robots crawl-delay and request-rate: no parallel calls.
        listings = self.promotion_pages()
        offers = []
        for sku, (path, _, _, _, _) in REVIEWED.items():
            if sku not in listings:
                continue
            time.sleep(1.1)
            page = http_get_text(BASE+path)
            item = self.parse(listings[sku], page, sku, utc_now_iso())
            if item:
                time.sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Euro Sklep exact product image unavailable")
                offers.append(item)
        return offers
