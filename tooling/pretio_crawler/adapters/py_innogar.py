"""Refresh a reviewed Innogar cash-price offer; no installment-price comparisons."""
from __future__ import annotations

import json
import re
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://innogar.com.py"
LISTING = BASE + "/ofertas/"
SLUG = "juego-de-comedor-tokyo-6s-off-white"
PDP = BASE + "/p/" + SLUG + "/"
TERMS = BASE + "/terminos/"
IMAGE = "https://media.innogar.com.py/f/e51c616274334e1a-1080.webp"
NAME = "Juego de Comedor Tokyo 6s Off White"
ID = "obs24-innogar-py-1789"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Innogar redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=12) as r:
        data = r.read(400001)
        if r.status != 200 or r.geturl() != url or len(data) > 400000:
            raise ValueError("Innogar unexpected URL/size")
        return data.decode("utf-8")


def _one(rows):
    if len(rows) != 1:
        raise ValueError("Innogar missing or ambiguous evidence")
    return rows[0]


def _price(pattern, html):
    return int(_one(re.findall(pattern, unescape(html))).replace(".", ""))


def _identity(raw):
    p = json.loads(unescape(raw))
    if (p.get("id"), p.get("slug"), p.get("nombre"), p.get("cod"), p.get("foto")) != (
            1789, SLUG, NAME, "AR-4373", "f/e51c616274334e1a:webp:1080,720,360"):
        raise ValueError("Innogar reviewed identity changed")
    return p


class PyInnogarAdapter:
    name = "py_innogar"
    country = "PY"
    retailer = "Innogar"
    catalog_id = "innogar-py-ofertas"
    max_items = 1

    def parse(self, listing, detail, locations, stamp):
        cards = re.findall(r'<article class="tarj con-oferta" data-prod data-id="1789" data-p="([^"]+)">(.*?)</article>', listing, re.S)
        if not cards:
            return None
        raw, card = _one(cards)
        lp = _identity(raw)
        if 'class="stk ok"' not in card or f'href="/p/{SLUG}/"' not in card or IMAGE not in card:
            return None
        old = _price(r'<p class="antes"><span class="sr">Antes </span>Gs\.\s*([0-9.]+)</p>', card)
        current = _price(r'<p class="precio rebaja"><span class="sr">Ahora </span>Gs\.\s*([0-9.]+)</p>', card)
        if (lp.get("antes"), lp.get("precio")) != (old, current):
            raise ValueError("Innogar listing price mismatch")
        dp = _identity(_one(re.findall(r'<article class="ficha wrap" id="ficha" data-prod data-ficha data-id="1789" data-p="([^"]+)"', detail)))
        box = _one(re.findall(r'<div class="v v-contado">(.*?)</div>', detail, re.S))
        if (_price(r'<p class="antes"><span class="sr">Antes </span>Gs\.\s*([0-9.]+)</p>', box),
            _price(r'<p class="grande rebaja">Gs\.\s*([0-9.]+)</p>', box)) != (old, current) or (dp.get("antes"), dp.get("precio")) != (old, current):
            raise ValueError("Innogar cash price mismatch")
        products = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S):
            p = json.loads(raw)
            if isinstance(p, dict) and p.get("@type") == "Product":
                products.append(p)
        p = _one(products); o = p.get("offers", {})
        if (p.get("name") != NAME or p.get("sku") != "AR-4373" or p.get("brand", {}).get("name") != "Innogar"
                or not p.get("image") or p["image"][0] != IMAGE or o.get("price") != current
                or o.get("priceCurrency") != "PYG" or o.get("url") != PDP
                or o.get("itemCondition") != "https://schema.org/NewCondition"
                or o.get("seller", {}).get("name") != "Innogar"):
            raise ValueError("Innogar PDP identity or price changed")
        if o.get("availability") != "https://schema.org/InStock":
            return None
        if not re.search(r'<button class="btn g agregar" type="button" data-accion="agregar">', detail):
            return None
        if not 0 < current < old or (old-current)*100 < old*5:
            return None
        return CrawledOffer(id=ID,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
            product_name=NAME+" (contado; IVA incluido; envío según destino)",normal_price=str(old),promo_price=str(current),
            currency="PYG",image_url=IMAGE,source_url=PDP,observed_at=stamp,brand="Innogar",locations=locations)

    def fetch(self, root, today):
        loc = canonical_country_location(root, self.country)
        rows = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        row = _one([i for i in rows if i["id"] == self.catalog_id])
        if row.get("url") != LISTING or row.get("locations") != loc:
            raise ValueError("Innogar catalog scope changed")
        items = json.loads((root/"pretio/promos/highlights/global/PY.json").read_bytes())["items"]
        if any(i["catalog_id"] == self.catalog_id and (i["id"] != ID or i["locations"] != loc) for i in items):
            raise ValueError("Innogar unreviewed prior product")
        terms = _get(TERMS)
        if "Al interior del país enviamos por transportadora" not in terms or "El armado está incluido en todo el país" not in terms:
            raise ValueError("Innogar coverage changed")
        sleep(1)
        listing = _get(LISTING)
        sleep(1)
        offer = self.parse(listing, _get(PDP), loc, utc_now_iso())
        if offer is None:
            return []
        sleep(1)
        if not _image_live(offer.image_url):
            raise ValueError("Innogar image unavailable")
        return [offer]
