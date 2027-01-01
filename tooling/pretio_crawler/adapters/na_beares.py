"""Refresh exact reviewed Beares Namibia cash-price offers."""
from __future__ import annotations

import json
from dataclasses import replace
import re
import time
from decimal import Decimal
from html import unescape
from urllib.request import Request, urlopen

from ..models import CrawledOffer, USER_AGENT, http_get_text, http_get_json, utc_now_iso

LISTING = "https://www.beares.co.na/promotions"
LOCATION = {"type": "country", "country_code": "NA", "country": "Namibia"}
# SKU, Magento ID, exact detail URL, visible title, reviewed feed title, individual image.
REVIEWED = {
    '711408': ('1492', 'https://www.beares.co.na/711408-55-ultra-hd-smart-tv-with-apps', '55” Ultra HD Smart TV with Apps', 'Samsung 55-inch Ultra HD Smart TV UA55DU7000KXXA (cash; check store stock)', 'https://www.beares.co.na/api/catalog/product/7/1/711408_Samsung_UA55DU7000KXXA_55_UHD_smart_LED_Isolate_HR_3689.jpg?width=312&height=207&store=en_na&image-type=small_image'),
    '711513': ('1554', 'https://www.beares.co.na/catalog/product/view/id/1554/s/36l-black-microwave/category/196/', '36L Black Microwave', 'Russell Hobbs 36L Black Microwave RHEM36PO42DB (cash; while stocks last)', 'https://www.beares.co.na/api/catalog/product/7/1/711513_RUSSELL_HOBBS_RHEM36PO42DB_36LT_BB_MWO_Isolate1_HR_4229.jpg?width=312&height=207&store=en_na&image-type=small_image'),
    '711543': ('1403', 'https://www.beares.co.na/jamie-6-piece-cookware-set', 'Jamie 6-Piece Cookware Set', 'Jamie 6-piece cookware set (cash; while stocks last)', 'https://www.beares.co.na/api/catalog/product/7/1/711543_Jamie_6pcs_red_cookware_Lifestyle1_HR_a119.jpg?width=312&height=207&store=en_na&image-type=small_image'),
    '711549': ('1443', 'https://www.beares.co.na/catalog/product/view/id/1443/s/sound-bar-with-subwoofer/category/196/', 'Sound Bar with Subwoofer', 'Hisense AX5100Q 5.1 Dolby Atmos Sound Bar with Subwoofer (cash; while stocks last)', 'https://www.beares.co.na/api/catalog/product/7/1/711549_Hisense_AX5100Q_5.1_Dolby_Atmos_Sound_Bar_Isolate_HR_107d.jpg?width=312&height=207&store=en_na&image-type=small_image'),
    '708078': ('1408', 'https://www.beares.co.na/40-full-hd-smart-tv-with-apps', '40” Full HD Smart TV with Apps', 'Hisense 40-inch Full HD Smart TV 40A4G (cash; check store stock)', 'https://www.beares.co.na/api/catalog/product/7/0/708078_Hisense_40A4G_40inch_FHD_Smart_LED_Isolate_Web_f663.jpg?width=312&height=207&store=en_na&image-type=small_image'),
}

REGIONAL_SKUS = {"711513", "711543", "711549"}
CITY_LOCATIONS = {'Ondangwa': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:3371207', 'province': 'Oshana Region', 'city_code': 'geonames:3354247', 'city': 'Ondangwa'}, 'Ongwediva': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:3371207', 'province': 'Oshana Region', 'city_code': 'geonames:3354147', 'city': 'Ongwediva'}, 'Oshakati': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:3371207', 'province': 'Oshana Region', 'city_code': 'geonames:3354021', 'city': 'Oshakati'}, 'Katima Mulilo': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:1090052', 'province': 'Zambezi Region', 'city_code': 'geonames:877178', 'city': 'Katima Mulilo'}, 'Tsumeb': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:3371208', 'province': 'Oshikoto Region', 'city_code': 'geonames:3352593', 'city': 'Tsumeb'}, 'Grootfontein': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:3371209', 'province': 'Otjozondjupa Region', 'city_code': 'geonames:3357114', 'city': 'Grootfontein'}, 'Rundu': {'type': 'city', 'country_code': 'NA', 'country': 'Namibia', 'province_code': 'geonames:8693188', 'province': 'Kavango East', 'city_code': 'geonames:3353383', 'city': 'Rundu'}}
STOCK_API = "https://www.beares.co.na/rest/V1/user-journey/store-location/get-all/"


def _text(value):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())


def _price_pair(html, product_id):
    promos = re.findall(r'id="product-price-' + product_id +
                        r'"\s+data-price-amount="([0-9]+\.[0-9]{2})"\s+data-price-type="finalPrice"', html)
    normals = re.findall(r'<span class="original-price"><span class="price-label">Was</span>\s*'
                         r'<span class="price">N\$ ([0-9,]+\.[0-9]{2})</span>', html)
    if not promos or not normals or len(set(promos)) != 1 or len(set(normals)) != 1:
        raise ValueError("Beares missing or ambiguous cash price")
    return Decimal(normals[0].replace(",", "")), Decimal(promos[0])


def _image_live(url):
    try:
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"}), timeout=10) as r:
            data = r.read(16)
            mime = r.headers.get_content_type()
            return (r.status == 200 and r.geturl() == url and
                    ((mime == "image/jpeg" and data[:3] == b"\xff\xd8\xff") or
                     (mime == "image/webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP")))
    except Exception:
        return False


class NaBearesAdapter:
    name = "na_beares"
    country = "NA"
    catalog_id = "beares-na-promotions"
    retailer = "Beares"
    max_items = len(REVIEWED)

    @staticmethod
    def on_listing(listing, sku):
        """True if the reviewed product has one card on the promotions listing.

        A product absent from a recognisable, single-page listing has left the
        promotion: it is dropped, not an error. Duplicates, a listing with no
        product cards at all, or a paginated listing stay errors so prior
        items are kept.
        """
        if 'id="product-item-info_' not in listing:
            raise ValueError("Beares promotions listing unrecognised")
        if "pages-item-next" in listing:
            raise ValueError("Beares promotions listing paginated")
        count = listing.count('id="product-item-info_' + REVIEWED[sku][0] + '"')
        if count > 1:
            raise ValueError("Beares product missing or ambiguous")
        return count == 1

    def parse(self, listing, detail, sku, observed):
        product_id, url, title, feed_title, image = REVIEWED[sku]
        anchor = 'id="product-item-info_' + product_id + '"'
        if not self.on_listing(listing, sku):
            return None
        start = listing.index(anchor)
        end = listing.find('class="product-item-info', start + len(anchor))
        card = listing[start:end if end >= 0 else start + 16000]
        links = re.findall(r'<a class="product-item-link" href="([^"]+)">([^<]+)</a>', card)
        images = re.findall(r'<img class="product-image-photo"[^>]*\ssrc="([^"]+)"', card)
        if (len(links) != 1 or unescape(links[0][0]) != url or _text(links[0][1]) != title or
                list(map(unescape, images)) != [image]):
            raise ValueError("Beares listing identity or image mismatch")
        normal, promo = _price_pair(card, product_id)
        # Scope detail to the primary purchase area, never related products.
        ends = re.findall(r'<div class="instore-stock-status-wrapper[^"]*"', detail)
        if len(ends) != 1:
            raise ValueError("Beares product detail format changed")
        primary = detail[:detail.index(ends[0])]
        titles = re.findall(r'<h1 class="page-title"[^>]*>\s*<span[^>]+itemprop="name">([^<]+)</span></h1>', primary)
        sku_rows = re.findall(r'<div class="value" itemprop="sku">([^<]+)</div>', primary)
        if (list(map(_text, titles)) != [title] or not sku_rows or set(sku_rows) != {sku} or
                '<div class="stock available" title="Availability"><span>In stock</span></div>' not in primary or
                '<meta itemprop="priceCurrency" content="NAD" />' not in primary or
                f'<meta itemprop="price" content="{promo:.2f}" />' not in primary or
                _price_pair(primary, product_id) != (normal, promo)):
            raise ValueError("Beares detail identity, stock, currency or cash price mismatch")
        if not (normal > promo > 0 and (normal - promo) * 100 >= normal * 5):
            return None
        return CrawledOffer(id="obs24-beares-na-" + sku, catalog_id=self.catalog_id, retailer=self.retailer,
                            country="NA", product_name=feed_title, normal_price=f"{normal:.2f}",
                            promo_price=f"{promo:.2f}", currency="NAD", image_url=image,
                            source_url=LISTING + "#product-item-info_" + product_id,
                            observed_at=observed, locations=[LOCATION.copy()],
                            brand={"711513": "Russell Hobbs", "711549": "Hisense", "708078": "Hisense"}.get(sku),
                            package_size="36 L" if sku == "711513" else None)

    def verify_stock(self, row, sku, detail, data):
        configs = re.findall(r'class="store-switcher" data-mage-init=' + "'" + r"([^']+)" + "'", detail)
        if len(configs) != 1:
            raise ValueError("Beares branch stock endpoint missing")
        config = json.loads(unescape(configs[0])).get("Vaimo_LewisGroupStockProvider/js/store-switcher", {})
        if config.get("stockApiUrl") != STOCK_API + ":sku" or config.get("productSku") != sku:
            raise ValueError("Beares branch stock endpoint or SKU mismatch")
        if not isinstance(data, list) or not data:
            raise ValueError("Beares branch stock response missing")
        available = set()
        for branch in data:
            if (branch.get("country") != "NA" or not isinstance(branch.get("city"), str) or
                    not isinstance(branch.get("name"), str) or not isinstance(branch.get("location_quantities"), list) or
                    type(branch.get("is_in_stock")) is not bool):
                raise ValueError("Beares branch stock schema changed")
            exact = [q for q in branch["location_quantities"] if q.get("name") == branch["name"]]
            if len(exact) != 1 or type(exact[0].get("quantity")) is not int:
                raise ValueError("Beares exact branch stock ambiguous")
            if branch["is_in_stock"] and exact[0]["quantity"] > 0:
                available.add(branch["city"])
        if not available:
            return None
        if sku not in REGIONAL_SKUS:
            return row  # National advertised cash price, with explicit store-stock caveat.
        locations = [loc.copy() for city, loc in CITY_LOCATIONS.items() if city in available]
        return replace(row, locations=locations) if locations else None

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("Beares catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/NA.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in {"obs24-beares-na-" + sku for sku in REVIEWED} or any(loc != LOCATION and loc not in CITY_LOCATIONS.values() for loc in row["locations"])):
                raise ValueError("Beares unreviewed prior item")
        listing = http_get_text(LISTING)
        offers = []
        for sku, (_, url, *_) in REVIEWED.items():
            if not self.on_listing(listing, sku):
                continue  # Promotion ended for this product.
            time.sleep(1.1)
            detail = http_get_text(url)
            row = self.parse(listing, detail, sku, utc_now_iso())
            if row:
                time.sleep(1.1)
                row = self.verify_stock(row, sku, detail, http_get_json(STOCK_API + sku))
            if row:
                time.sleep(1.1)
                if not _image_live(row.image_url):
                    raise ValueError("Beares exact individual image unavailable")
                offers.append(row)
        return offers
