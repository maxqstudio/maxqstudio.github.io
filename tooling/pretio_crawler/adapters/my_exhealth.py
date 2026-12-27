"""Refresh the two reviewed EX Excellence Health Bayan Lepas online offers."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from pathlib import Path

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = 'https://exhealth.com.my/'
LOCATION = {'type': 'city', 'country_code': 'MY', 'country': 'Malaysia',
            'province_code': 'geonames:1733047', 'province': 'Penang',
            'city_code': 'geonames:1735102', 'city': 'Bayan Lepas'}
REVIEWED = {
    'C046': ('c046-country-farm-organics-avocado-oil-250ml', 'avocado3.png',
             '[C046] Country Farm Organics Cold Pressed Unrefined Avocado Oil 有机鳄梨油 (250ml)',
             'Country Farm Organics Cold Pressed Unrefined Avocado Oil 250 ml', '250 ml'),
    'C008': ('country-farm-organics-wildflower-honey-1kg', 'wflower-honey-single.png',
             '[C008] Country Farm Organics Wildflower Honey 1kg天然野花蜂蜜',
             'Country Farm Organics Wildflower Honey 1 kg', '1 kg'),
}


def _one(values, label):
    if len(values) != 1:
        raise ValueError(f'EX Health uncertain {label}')
    return values[0]


def _money(text):
    if not isinstance(text, str) or not re.fullmatch(r'[0-9]+\.[0-9]{2}', text):
        raise ValueError('EX Health invalid money')
    return Decimal(text)


def _prices(html):
    def price(tag):
        fragment = _one(re.findall(fr'<{tag} aria-hidden="true">(.*?)</{tag}>', html, re.S), tag)
        text = unescape(re.sub(r'<[^>]+>', '', fragment)).strip()
        if not text.startswith('RM'):
            raise ValueError('EX Health currency changed')
        return _money(text[2:])
    return price('del'), price('ins')


class MyExHealthAdapter:
    name = 'my_exhealth'
    country = 'MY'
    catalog_id = 'ex-excellence-health-my-bayan-lepas-promos'
    retailer = 'EX Excellence Health'
    max_items = len(REVIEWED)

    def parse(self, home, detail, sku, observed):
        slug, image_name, official_title, title, size = REVIEWED[sku]
        url = BASE + 'product/' + slug + '/'
        image = BASE + 'wp-content/uploads/2024/04/' + image_name
        heading = _one(list(re.finditer(r'<h[1-6][^>]*>\s*Special Promotion Products\s*</h[1-6]>', home)), 'promotion section')
        section = re.search(r'<ul[^>]*class="products columns-4"[^>]*>(.*?)</ul>', home[heading.end():], re.S)
        if not section:
            raise ValueError('EX Health missing promotion cards')
        card = _one([row for row in re.findall(r'<li\b[^>]*>.*?</li>', section[1], re.S)
                     if f'href="{url}"' in row], 'reviewed card')
        classes = _one(re.findall(r'<li class="([^"]+)"', card), 'card classes').split()
        if not {'sale', 'instock', 'purchasable', 'product-type-simple'} <= set(classes):
            raise ValueError('EX Health card stock/purchase terms changed')
        if unescape(_one(re.findall(r'<h2 class="woocommerce-loop-product__title">(.*?)</h2>', card), 'card title')) != official_title:
            raise ValueError('EX Health card identity changed')
        if image + ' 1000w' not in card:
            raise ValueError('EX Health card image changed')
        normal, promo = _prices(card)
        candidates = [json.loads(raw) for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S)]
        product = _one([p for p in candidates if isinstance(p, dict) and p.get('@type') == 'Product'], 'product data')
        if (product.get('sku'), product.get('name'), product.get('url'), product.get('image')) != (sku, official_title, url, image):
            raise ValueError('EX Health reviewed product changed')
        offer = _one(product.get('offers', []), 'offer')
        if (offer.get('@type') != 'Offer' or offer.get('url') != url or offer.get('priceCurrency') != 'MYR'
                or offer.get('availability') != 'http://schema.org/InStock'
                or offer.get('seller', {}).get('url') != BASE.rstrip('/')
                or offer.get('priceSpecification', {}).get('priceCurrency') != 'MYR'
                or _money(offer.get('price')) != promo
                or _money(offer.get('priceSpecification', {}).get('price')) != promo):
            raise ValueError('EX Health inconsistent offer')
        detail_price = _one(re.findall(r'<p class="price">(.*?)</p>', detail, re.S), 'detail price')
        if _prices(detail_price) != (normal, promo):
            raise ValueError('EX Health inconsistent displayed price')
        if not re.search(r'<img\b[^>]*class="[^"]*\bwp-post-image\b[^"]*"[^>]*data-src="' + re.escape(image) + r'"', detail):
            raise ValueError('EX Health individual image not displayed')
        if promo <= 0 or normal <= promo or (normal - promo) * 100 < normal * 5:
            return None
        # Generic priceValidUntil is not a verified campaign end date.
        return CrawledOffer(id='obs24-exhealth-my-' + sku.lower(), catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country,
                            product_name=title + ' (Bayan Lepas online; delivery varies)',
                            normal_price=f'{normal:.2f}', promo_price=f'{promo:.2f}', currency='MYR',
                            source_url=url, image_url=image, observed_at=observed,
                            package_size=size, locations=[LOCATION.copy()])

    def fetch(self, root: Path, today):
        catalog = json.loads((root / 'pretio/promos/catalog_app.json').read_bytes())
        entry = _one([x for x in catalog['items'] if x['id'] == self.catalog_id], 'catalog')
        if entry.get('url') != BASE or entry.get('locations') != [LOCATION] or entry.get('status') != 'active':
            raise ValueError('EX Health catalog changed')
        feed = json.loads((root / 'pretio/promos/highlights/global/MY.json').read_bytes())
        for row in feed['items']:
            if row['catalog_id'] == self.catalog_id and (row['id'] not in {'obs24-exhealth-my-' + sku.lower() for sku in REVIEWED}
                    or row['locations'] != [LOCATION]):
                raise ValueError('EX Health unexpected prior item')
        home = http_get_text(BASE)
        items = []
        for sku, (slug, *_) in REVIEWED.items():
            item = self.parse(home, http_get_text(BASE + 'product/' + slug + '/'), sku, utc_now_iso())
            if item:
                if not _image_live(item.image_url):
                    raise ValueError('EX Health reviewed image unavailable')
                items.append(item)
        return items
