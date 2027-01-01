"""Refresh reviewed Electrojet cash-price savings from public monthly offers."""
from __future__ import annotations

import html
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from ..models import CrawledOffer, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://electrojet.com.py"
LISTING = BASE + "/ofertas-del-mes"
IMAGE_BASE = "https://www.electrojet.com.py/images/productos/"
REVIEWED = {
    "22836": ("air-fryer-jet-65lts-af6021-d-220v50hz", "Air Fryer JET 6,5Lts. AF6021-D 220V/50HZ",
              "png", "Air Fryer JET 6,5 L AF6021-D", "JET", "6.5 L"),
    "24077": ("horno-goodweather-elctrico-45-lts-gw-45f", "Horno GOODWEATHER Eléctrico 45 Lts. GW-45F",
              "png", "Horno GOODWEATHER Eléctrico 45 L GW-45F", "GOODWEATHER", "45 L"),
    "20816": ("congelador-jet-120-lts-bdw-116", "Congelador JET 120 Lts. BD(W)-116",
              "jpg", "Congelador JET 120 L BD(W)-116", "JET", "120 L"),
}
MONEY = r"([1-9][0-9]{0,2}(?:\.[0-9]{3})*)"
CASH = r'Gs\.\s*(?:<!-- -->)?\s*' + MONEY


def _page(url):
    with urllib.request.urlopen(url, timeout=15) as r:
        if r.status != 200 or r.geturl() != url:
            raise ValueError("Electrojet page redirected")
        data = r.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Electrojet page too large")
    return data.decode("utf-8")


def _plain(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _money(s):
    return int(s.replace(".", ""))


class PyElectrojetAdapter:
    name = "py_electrojet"
    country = "PY"
    catalog_id = "electrojet-py-ofertas-del-mes"
    retailer = "Electrojet"
    max_items = len(REVIEWED)

    @staticmethod
    def validate_policy(prices, delivery):
        if "descuentos adicionales a los de nuestros salones" not in _plain(prices):
            raise ValueError("Electrojet online discount policy changed")
        if "la empresa tercerizada de Courrier" not in _plain(delivery):
            raise ValueError("Electrojet delivery scope changed")

    def parse(self, listing, page, sku, locations, observed):
        slug, title, extension, label, brand, size = REVIEWED[sku]
        path = "/producto/" + slug
        url = BASE + path
        image = IMAGE_BASE + sku + "/fotos/" + slug + "." + extension
        month = datetime.fromisoformat(observed.replace("Z", "+00:00")).astimezone(ZoneInfo("America/Asuncion")).month
        months = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
                  "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre")
        headings = re.findall(r"<h1[^>]*>(.*?)</h1>", listing, re.S)
        if not any("superofertas de " + months[month-1] in _plain(h) for h in headings):
            raise ValueError("Electrojet current monthly collection missing")
        cards = re.findall(r'<a class="block h-full" href="' + re.escape(path) + r'">(.*?)</a>', listing, re.S)
        if not cards:
            return None
        if len(cards) != 1:
            raise ValueError("Electrojet ambiguous listing product")
        card = cards[0]
        if title not in _plain(card) or not re.search(r'aria-selected="true"[^>]*>Al contado</div>', card):
            raise ValueError("Electrojet cash selection or product identity changed")
        old = re.findall(r'<p class="[^"]*line-through[^"]*">' + CASH + r'</p>', card)
        new = re.findall(r'<span class="[^"]*text-primary-blue block">' + CASH + r'</span>', card)
        saving = re.findall(r'Te ahorrás ' + CASH + r'</p>', card)
        if not old and not saving:
            return None
        if not (len(old) == len(new) == len(saving) == 1):
            raise ValueError("Electrojet cash offer malformed")
        normal, promo, discount = map(_money, (old[0], new[0], saving[0]))
        if normal <= promo or promo <= 0 or discount != normal-promo:
            raise ValueError("Electrojet cash savings inconsistent")
        if discount * 100 < normal * 5:
            return None
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        products = [p for p in docs if isinstance(p, dict) and p.get("@type") == "Product"]
        if len(products) != 1:
            raise ValueError("Electrojet product schema ambiguous")
        p = products[0]
        if p.get("sku") != sku or p.get("name") != title or p.get("image") != image:
            raise ValueError("Electrojet product identity or image changed")
        o = p.get("offers", {})
        if (o.get("@type") != "Offer" or o.get("url") != url or o.get("priceCurrency") != "PYG"
                or o.get("itemCondition") != "https://schema.org/NewCondition"):
            raise ValueError("Electrojet offer identity changed")
        if o.get("availability") == "https://schema.org/OutOfStock":
            return None
        if o.get("availability") != "https://schema.org/InStock" or type(o.get("price")) is not int or o["price"] != promo:
            raise ValueError("Electrojet stock or price mismatch")
        matches = re.findall(r'Precio contado</p></div><div class="flex items-baseline gap-3"><span class="[^"]+">' + CASH
                             + r'</span><span class="[^"]*line-through[^"]*">' + CASH + r'</span>', page)
        if len(matches) != 1 or tuple(map(_money, matches[0])) != (promo, normal):
            raise ValueError("Electrojet PDP cash prices mismatch")
        if not re.search(r'>Disponible</span>', page.split("Precio contado", 1)[0]):
            raise ValueError("Electrojet visible stock missing")
        return CrawledOffer(id="obs24-electrojet-py-" + sku, country=self.country, catalog_id=self.catalog_id,
                            retailer=self.retailer, product_name=label+" (precio al contado; envío según ubicación)",
                            normal_price=str(normal), promo_price=str(promo), currency="PYG", image_url=image,
                            source_url=url, observed_at=observed, brand=brand, package_size=size, locations=locations)

    def fetch(self, root, today):
        locations = canonical_country_location(root, self.country)
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != locations:
            raise ValueError("Electrojet catalog scope changed")
        self.validate_policy(_page(BASE+"/politicas/precios-y-ajustes"), _page(BASE+"/politicas/delivery-y-pick-up"))
        listing = _page(LISTING)
        def one(sku):
            item = self.parse(listing, _page(BASE+"/producto/"+REVIEWED[sku][0]), sku, locations, utc_now_iso())
            if item and not _image_live(item.image_url):
                raise ValueError("Electrojet image unavailable")
            return item
        with ThreadPoolExecutor(max_workers=2) as pool:
            return [x for x in pool.map(one, REVIEWED) if x]
