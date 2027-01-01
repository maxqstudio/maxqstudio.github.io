"""Refresh the reviewed Dadalala Dresanala A online offer without inferred expiry."""
from __future__ import annotations

import json
import re
from html import unescape
from time import sleep
from urllib.request import Request, urlopen

from ..models import CrawledOffer, http_get_text, utc_now_iso

BASE = "https://www.dadalala.com"
LISTING = BASE + "/katalog"
PDP = BASE + "/hampers/493/hampers-dresanala-paket-a"
DELIVERY = BASE + "/blog/grosir-talenan-kayu"
IMAGE = BASE + "/wp-content/uploads/2026/12/Hampers-Dresanala-Paket-A.webp"
THUMB = IMAGE.replace(".webp", "-170x170.webp")
CART_THUMB = IMAGE.replace(".webp", "-75x85.webp")
NAME = "DADALALA Hampers DRESANALA, Peralatan Dapur [Paket A]"
SKU = "819908729619"
LOCATION = {"type": "country", "country_code": "ID", "country": "Indonesia"}


def _one(values):
    if len(values) != 1:
        raise ValueError("Dadalala ambiguous field")
    return next(iter(values))


def _price(section, cls):
    return int(_one(re.findall(r'<span class="' + cls + r'">Rp ([0-9]+(?:\.[0-9]{3})*)</span>', section)).replace(".", ""))


def _cart(form, normal, promo):
    if not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
        return False
    for name, val in (("my-item-id", "493/-/"), ("my-item-name", NAME),
                      ("my-item-url", PDP), ("my-item-price", str(promo))):
        actual = _one(re.findall(r'<input\b[^>]*name="' + name + r'"[^>]*value="([^"]+)"', form))
        if unescape(actual) != val:
            raise ValueError("Dadalala cart identity/price mismatch")
    if CART_THUMB not in form or not re.search(r'<button\b[^>]*name="my-add-button"', form):
        raise ValueError("Dadalala cart image or purchase control changed")
    return True


class IdDadalalaAdapter:
    name = "id_dadalala"
    country = "ID"
    retailer = "Dadalala"
    catalog_id = "dadalala-id-katalog"
    max_items = 1

    def parse(self, listing, detail, delivery, observed):
        cards = [x for x in listing.split('<div class="gridpad">')[1:]
                 if f'href="{PDP}" rel="bookmark"' in x]
        if not cards:
            return None
        card = _one(cards)
        if f'title="{NAME}"' not in card or THUMB not in card:
            raise ValueError("Dadalala listing identity changed")
        stock = _one(re.findall(r'<div class="small stock_kode"[^>]*>(.*?)</div>', card, re.S))
        if "Tersedia" not in stock:
            return None
        if not re.search(r'</font>\s*/\s*'+SKU+r'\s*$', stock):
            raise ValueError("Dadalala SKU changed")
        if 'class="disclabel"' not in card:
            return None
        promo, normal = _price(card, "hargathumb"), _price(card, "coret small")
        cform = _one(re.findall(r'<form\b[^>]*action="'+re.escape(PDP)+r'"[^>]*>(.*?)</form>',card,re.S))
        if not _cart(cform, normal, promo):
            return None
        section = _one(re.findall(r'<div class="boxdetail">(.*?)</form>', detail, re.S))
        if _one(re.findall(r'<h1>(.*?)</h1>', section, re.S)).strip() != NAME:
            raise ValueError("Dadalala detail identity changed")
        if not re.search(r'<td>Kode</td>\s*<td>'+SKU+r'</td>', section):
            raise ValueError("Dadalala detail SKU changed")
        stock_detail = _one(re.findall(r'<td>Stok</td>\s*<td>(.*?)</td>', section, re.S))
        if "Tersedia" not in stock_detail:
            return None
        qty = _one(re.findall(r'</font>\s*\(([0-9]+)\)', stock_detail))
        if int(qty) <= 0:
            return None
        if (_price(section,"harga"),_price(section,"coret")) != (promo,normal):
            raise ValueError("Dadalala listing/detail price mismatch")
        if not _cart(section, normal, promo):
            return None
        if set(re.findall(r'<meta property="og:image" content="([^"]+)"', detail)) != {IMAGE}:
            raise ValueError("Dadalala primary image changed")
        if not re.search(r'<img\b[^>]*src="'+re.escape(IMAGE)+r'"[^>]*alt="Hampers Dresanala Paket A"',detail):
            raise ValueError("Dadalala exact package image missing")
        if ("seluruh kota/kabupaten yang dapat dijangkau oleh jasa ekspedisi" not in delivery
                or "REGULER: J&T, JNE, SiCepat" not in unescape(detail)
                or "CARGO: JNE JTR, J&T Cargo" not in unescape(detail)):
            raise ValueError("Dadalala delivery scope changed")
        return CrawledOffer(id="obs24-dadalala-id-493",catalog_id=self.catalog_id,
                            retailer=self.retailer,country=self.country,
                            product_name="Dadalala Hampers Dresanala Paket A (online; ongkir terpisah)",
                            normal_price=str(normal),promo_price=str(promo),currency="IDR",
                            image_url=IMAGE,source_url=PDP,observed_at=observed,
                            brand="Dadalala",locations=[LOCATION.copy()])

    def fetch(self, root, today):
        rows = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        c = _one([r for r in rows if r["id"] == self.catalog_id])
        if c["url"] != LISTING or c["locations"] != [LOCATION]:
            raise ValueError("Dadalala catalog scope changed")
        h = {"User-Agent":"PretioCatalog/1.0","Accept":"text/html"}
        listing = http_get_text(LISTING,headers=h)
        sleep(1.1)
        detail = http_get_text(PDP,headers=h)
        sleep(1.1)
        delivery = http_get_text(DELIVERY,headers=h)
        o = self.parse(listing,detail,delivery,utc_now_iso())
        if o:
            sleep(1.1)
            with urlopen(Request(IMAGE,headers={**h,"Accept":"image/webp"}),timeout=8) as resp:
                magic = resp.read(12)
                if (resp.status != 200 or resp.geturl() != IMAGE
                        or resp.headers.get_content_type() != "image/webp"
                        or magic[:4] != b"RIFF" or magic[8:12] != b"WEBP"):
                    raise ValueError("Dadalala image unavailable")
        return [o] if o else []
