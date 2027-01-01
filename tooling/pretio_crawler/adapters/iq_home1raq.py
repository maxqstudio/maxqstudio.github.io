"""Refresh the reviewed Home1raq nationwide online offer from public HTML."""
from __future__ import annotations

import json
import re
from html import unescape
from time import sleep

from ..models import CrawledOffer, canonical_country_location, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.home1raq.com"
LISTING = BASE + "/products?promo=1"
SKU = "cmwahuj5b00076nhiulpxnajn"
PATH = "/p/" + SKU
NAME = "مسدس رش ماء بـ8 أنماط وخزان صابون"
IMAGE = ("https://czumsdewnyvlryvcwrfa.supabase.co/storage/v1/object/public/products/products/"
         "b17cb38e-b180-439e-b7db-e0c6b683ba86.webp")
SHIPPING = "توصيل مجاني لجميع أنحاء العراق"


def _one(pattern, text):
    values = re.findall(pattern, text, re.S)
    if len(values) != 1:
        raise ValueError("Home1raq missing or ambiguous field")
    return unescape(values[0]).strip()


def _money(value):
    value = value.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")).replace("٬", ",")
    if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
        raise ValueError("Home1raq malformed IQD amount")
    return int(value.replace(",", ""))


def listing_prices(html):
    if not re.search(r'<h1[^>]*>العروض والخصومات</h1>', html) or "عدد النتائج:" not in html:
        raise ValueError("Home1raq sale listing identity missing")
    cards = re.findall(r'<a\b[^>]*href="' + re.escape(PATH) + r'"[^>]*>(.*?)</a>', html, re.S)
    if not cards:
        # The reviewed item can move to another page. Do not declare it gone
        # without checking the complete current sale listing.
        raise ValueError("Home1raq reviewed product absent from first sale page")
    if len(cards) != 1:
        raise ValueError("Home1raq ambiguous listing card")
    card = cards[0]
    if _one(r'<h3[^>]*>([^<]+)</h3>', card) != NAME:
        raise ValueError("Home1raq identity changed")
    if not re.search(r'<span\b[^>]*>عرض</span>', card):
        return None
    normal = _money(_one(r'<span\b[^>]*class="[^"]*line-through[^"]*"[^>]*>([^<]+)</span>', card))
    promo = _money(_one(r'<span\b[^>]*class="[^"]*font-black[^"]*"[^>]*>([^<]+)</span>', card))
    if "دينار عراقي" not in card:
        raise ValueError("Home1raq currency changed")
    return normal, promo


class IqHome1raqAdapter:
    name = "iq_home1raq"
    country = "IQ"
    catalog_id = "home1raq-iq-online-promotions"
    retailer = "Home1raq"
    max_items = 1

    def parse(self, html, prices, observed, locations):
        # Exclude scripts, related products and duplicated sticky action bar.
        page = re.sub(r'<script\b[^>]*>.*?</script>', '', html, flags=re.S | re.I)
        main = page.split("منتجات مشابهة", 1)[0]
        if _one(r'<h1[^>]*>([^<]+)</h1>', main) != NAME:
            raise ValueError("Home1raq reviewed product identity changed")
        if not re.search(r'<a\b[^>]*href="/products\?promo=1"[^>]*>ضمن العروض</a>', main):
            return None
        if SHIPPING not in main or "دينار عراقي" not in main:
            raise ValueError("Home1raq scope/currency changed")
        normal = _money(_one(r'<p\b[^>]*class="[^"]*line-through[^"]*"[^>]*>([٠-٩0-9٬,]+)\s*(?:<!-- -->\s*)?د\.ع</p>', main))
        promo = _money(_one(r'<span\b[^>]*class="[^"]*font-black[^"]*"[^>]*>([٠-٩0-9٬,]+)</span>', main))
        if (normal, promo) != prices:
            raise ValueError("Home1raq listing and detail prices differ")
        if not 0 < promo < normal or (normal-promo)*100 < normal*5:
            return None
        buttons = re.findall(r'<button\b([^>]*)>\s*أضف إلى السلة\s*</button>', main, re.S)
        if len(buttons) != 1:
            raise ValueError("Home1raq order state missing or ambiguous")
        if re.search(r'\s(?:disabled(?:\s|=|$)|aria-disabled="true")', buttons[0]):
            return None
        if not re.search(r'<img\b[^>]*src="' + re.escape(IMAGE) + r'"[^>]*>', main):
            raise ValueError("Home1raq reviewed image absent")
        return CrawledOffer(id="obs24-home1raq-iq-"+SKU, catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country, product_name=NAME,
                            normal_price=str(normal), promo_price=str(promo), currency="IQD",
                            image_url=IMAGE, source_url=BASE+PATH, observed_at=observed,
                            locations=locations)

    def fetch(self, root, today):
        loc = canonical_country_location(root, self.country)
        cat = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in cat["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != loc:
            raise ValueError("Home1raq catalog scope changed")
        prices = listing_prices(http_get_text(LISTING))
        if prices is None:
            return []
        sleep(1)
        offer = self.parse(http_get_text(BASE+PATH), prices, utc_now_iso(), loc)
        if offer is None:
            return []
        if not _image_live(offer.image_url):
            raise ValueError("Home1raq image unavailable")
        return [offer]
