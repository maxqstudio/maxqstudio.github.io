"""Refresh the reviewed AFC-3001 coffee table from A RUMAH's official promotions."""
from __future__ import annotations

import json
import re
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://arumahfurniture.com"
LISTING = BASE + "/"
PDP = BASE + "/shop/meja-kopi-buffet-tv-red-sun-art-6002-afc-3001/"
POLICY = BASE + "/how-to-shop/"
IMAGE = BASE + "/wp-content/uploads/2026/10/AFC-3001-angle-680.webp"
NAME = "Meja Kopi Kayu Solid AFC-3001"
ITEM = "obs24-arumah-id-11297"
SOURCE_AGENT = "PretioCatalogReader/1.0 (+https://maxqstudio.dev/pretio/catalog/)"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("A RUMAH redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": SOURCE_AGENT, "Accept": "text/html"}), timeout=12) as r:
        data = r.read(1000001)
        if r.status != 200 or r.geturl() != url or len(data) > 1000000:
            raise ValueError("A RUMAH unexpected response")
        return data.decode("utf-8")


def _one(rows):
    if len(rows) != 1:
        raise ValueError("A RUMAH missing or ambiguous evidence")
    return rows[0]


def _prices(body):
    def parse(tag):
        raw = _one(re.findall(r'<'+tag+r' aria-hidden="true">(.*?)</'+tag+r'>',body,re.S))
        visible = unescape(re.sub(r"<[^>]+>", "", raw)).strip()
        if not re.fullmatch(r"Rp[1-9][0-9]{0,2}(?:\.[0-9]{3})*",visible):
            raise ValueError("A RUMAH malformed IDR price")
        return int(visible[2:].replace(".",""))
    return parse("del"),parse("ins")


class IdArumahAdapter:
    name = "id_arumah"
    country = "ID"
    retailer = "A RUMAH Furniture"
    catalog_id = "arumah-id-promotions"
    max_items = 1

    def parse(self, listing, detail, loc, stamp):
        cards = re.findall(r'<li class="([^"]*\bpost-11282\b[^"]*)">(.*?)</li>',listing,re.S)
        if not cards:
            return None
        classes,card = _one(cards)
        if not {"instock","sale","purchasable","product-type-variable"} <= set(classes.split()):
            return None
        if f'href="{PDP}"' not in card or NAME not in card or IMAGE not in card:
            raise ValueError("A RUMAH listing identity changed")
        old,current = _prices(_one(re.findall(r'<span class="price">(.*?)</ins>',card,re.S))+"</ins>")
        if not 0 < current < old or (old-current)*100 < old*5:
            return None
        box = _one(re.findall(r'<div class="price arumah-price-card"[^>]*>(.*?)</div>',detail,re.S))
        if _prices(box)!=(old,current):
            raise ValueError("A RUMAH visible price mismatch")
        if not re.search(r'<div class="arumah-shipping-row"><span>Pengiriman</span><div><b>Indonesia</b>',detail):
            raise ValueError("A RUMAH delivery coverage changed")
        if f'<form class="variations_form cart" action="{PDP}"' not in detail or 'data-product_id="11282"' not in detail:
            raise ValueError("A RUMAH form identity changed")
        v = _one(json.loads(unescape(_one(re.findall(r"data-product_variations='([^']*)'",detail)))))
        if (v.get("variation_id"),v.get("sku"),v.get("attributes"),v.get("image_id"))!=(11297,"AFC 3001",{"attribute_type":"Coffe Table"},11287):
            raise ValueError("A RUMAH reviewed variation changed")
        if not all(v.get(k) is True for k in ("is_in_stock","is_purchasable","variation_is_active","variation_is_visible")) or v.get("backorders_allowed") is not False:
            return None
        if (v.get("display_regular_price"),v.get("display_price"))!=(old,current):
            raise ValueError("A RUMAH variant price mismatch")
        graph=[]
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',detail,re.S):
            j=json.loads(raw)
            if isinstance(j,dict):
                graph.extend(j.get("@graph",[]))
        p=_one([j for j in graph if j.get("@type")=="Product"])
        if (p.get("name"),p.get("url"),p.get("sku"),p.get("image"))!=(NAME,PDP,11282,IMAGE):
            raise ValueError("A RUMAH structured identity changed")
        o=_one(p.get("offers",[]))
        if o.get("availability")!="https://schema.org/InStock":
            return None
        if (o.get("url"),o.get("priceCurrency"),o.get("price"),o.get("seller",{}).get("name"),o.get("seller",{}).get("url"))!=(PDP,"IDR",str(current),"A RUMAH Furniture",BASE):
            raise ValueError("A RUMAH structured offer mismatch")
        spec=_one(o.get("priceSpecification",[]))
        if (spec.get("@type"),spec.get("priceCurrency"),spec.get("price"))!=("UnitPriceSpecification","IDR",str(current)):
            raise ValueError("A RUMAH price specification mismatch")
        # Retailer provides a generic structured date but no explicit sale period;
        # keep the confirmed price on the short observation window.
        return CrawledOffer(id=ITEM,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
            product_name=NAME+" (meja saja; online; konfirmasi ongkir)",normal_price=str(old),promo_price=str(current),
            currency="IDR",image_url=IMAGE,source_url=PDP,observed_at=stamp,locations=loc,variant="Coffee Table")

    def fetch(self, root, today):
        loc=canonical_country_location(root,self.country)
        row=_one([r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"]==self.catalog_id])
        if row.get("url")!=LISTING or row.get("locations")!=loc:
            raise ValueError("A RUMAH catalog scope changed")
        prior=json.loads((root/"pretio/promos/highlights/global/ID.json").read_bytes())["items"]
        if any(r["catalog_id"]==self.catalog_id and (r["id"]!=ITEM or r["locations"]!=loc) for r in prior):
            raise ValueError("A RUMAH unreviewed prior item")
        policy=_get(POLICY)
        if "pengiriman ke alamat Anda di Indonesia" not in policy or "jangkauan pengiriman bergantung pada tujuan dan pesanan" not in policy:
            raise ValueError("A RUMAH delivery terms changed")
        sleep(1)
        listing=_get(LISTING)
        sleep(1)
        row=self.parse(listing,_get(PDP),loc,utc_now_iso())
        if row is None:
            return []
        sleep(1)
        if not _image_live(IMAGE):
            raise ValueError("A RUMAH image unavailable")
        return [row]
