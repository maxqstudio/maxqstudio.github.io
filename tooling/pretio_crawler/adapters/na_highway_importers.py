"""Refresh reviewed Namibia online sale offers, with 24-hour observation expiry."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = 'https://highwayimporters.com.na'
LISTING = BASE + '/product-category/sale/'
LOCATION = {'type': 'country', 'country_code': 'NA', 'country': 'Namibia'}
REVIEWED = (
    (9431, '90cm-food-net', '90cm Anti Fly Food Cover Net', '90 cm Anti Fly Food Cover Net', '2026/06/1000733186.jpg', '90 cm'),
    (12515, '4pcs-fruit-storage-covers', '4pcs Fruit Storage Cover Containers', 'Fruit Storage Cover Containers, 4 pcs', '2026/09/1000996662.jpg', '4 pcs'),
)


def _one(values):
    if len(values) != 1:
        raise ValueError('Highway Importers missing/ambiguous field')
    return values[0]


def _money(value):
    if not re.fullmatch(r'[0-9]+\.[0-9]{2}', str(value)):
        raise ValueError('Highway Importers malformed price')
    return Decimal(str(value))


class NaHighwayImportersAdapter:
    name = 'na_highway_importers'
    country = 'NA'
    catalog_id = 'highway-importers-na-sale'
    retailer = 'Highway Importers'
    max_items = len(REVIEWED)

    def parse(self, html, row, observed):
        sku, slug, name, label, img, size = row
        url = BASE+'/product/'+slug+'/'
        image = BASE+'/wp-content/uploads/'+img
        products = []
        for raw in re.findall(r'<script[^>]*type=[\"\']application/ld\+json[\"\'][^>]*>(.*?)</script>', html, re.S):
            doc = json.loads(raw)
            if isinstance(doc, dict):
                products.extend(x for x in doc.get('@graph', []) if isinstance(x, dict) and x.get('@type') == 'Product')
        p = _one(products)
        if (p.get('name') != name or p.get('sku') != sku or p.get('url') != url
                or image not in p.get('image', []) or p.get('@id') != url+'#product'):
            raise ValueError('Highway Importers reviewed product identity changed')
        offer = _one(p.get('offers', []))
        if (offer.get('@type') != 'Offer' or offer.get('url') != url
                or offer.get('priceCurrency') != 'NAD' or offer.get('seller', {}).get('name') != self.retailer
                or offer.get('seller', {}).get('url') != BASE
                or not any(region.get('addressCountry') == 'NA' for ship in offer.get('shippingDetails', [])
                           for region in ship.get('shippingDestination', []))):
            raise ValueError('Highway Importers seller/currency/delivery changed')
        if offer.get('availability') == 'https://schema.org/OutOfStock':
            return None
        if offer.get('availability') != 'https://schema.org/InStock':
            raise ValueError('Highway Importers availability uncertain')
        units = _one(re.findall(r'<p class="stock in-stock">([0-9]+) in stock</p>', html))
        if int(units) <= 0:
            return None
        # A regular-price product that remains in the listing is not a sale.
        box = _one(re.findall(r'<p class="price">(.*?)</p>', html, re.S))
        if '<del' not in box or '<ins' not in box:
            return None
        box = unescape(box)
        normal = _money(_one(re.findall(r'Original price was: N\$([0-9]+\.[0-9]{2})\.', box)))
        promo = _money(_one(re.findall(r'Current price is: N\$([0-9]+\.[0-9]{2})\.', box)))
        specs = offer.get('priceSpecification', [])
        regular_spec = _one([s for s in specs if s.get('priceType') == 'https://schema.org/ListPrice'])
        promo_spec = _one([s for s in specs if 'priceType' not in s])
        if (any(s.get('@type') != 'UnitPriceSpecification' or s.get('priceCurrency') != 'NAD'
                or s.get('valueAddedTaxIncluded') is not True for s in (regular_spec, promo_spec))
                or _money(regular_spec.get('price')) != normal or _money(promo_spec.get('price')) != promo
                or _money(offer.get('price')) != promo):
            raise ValueError('Highway Importers visible gross price mismatch')
        if not (0 < promo < normal and (normal-promo)*100 >= normal*5):
            return None
        # WooCommerce exposes templated priceValidUntil, not a visible campaign end date.
        return CrawledOffer(id='obs24-highway-importers-na-'+str(sku), catalog_id=self.catalog_id,
                            retailer=self.retailer, country='NA', product_name=label+' (online; delivery extra; while stock lasts)',
                            normal_price=f'{normal:.2f}', promo_price=f'{promo:.2f}', currency='NAD',
                            source_url=url, image_url=image, observed_at=observed, locations=[LOCATION.copy()],
                            package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root/'pretio/promos/catalog_app.json').read_bytes())
        entry = _one([r for r in catalog['items'] if r['id'] == self.catalog_id])
        if entry.get('url') != LISTING or entry.get('locations') != [LOCATION]:
            raise ValueError('Highway Importers catalog identity changed')
        listing = http_get_text(LISTING)
        if 'product-category/sale' not in listing:
            raise ValueError('Highway Importers sale listing unavailable')
        result = []
        for row in REVIEWED:
            url = BASE+'/product/'+row[1]+'/'
            if not re.search(r'href=[\"\']'+re.escape(url)+r'[\"\']', listing):
                continue
            time.sleep(1.1)
            item = self.parse(http_get_text(url), row, utc_now_iso())
            if item:
                if not _image_live(item.image_url):
                    raise ValueError('Highway Importers reviewed image unavailable')
                result.append(item)
        return result
