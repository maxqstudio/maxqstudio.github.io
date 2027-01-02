"""Refresh reviewed Furniture Direct clearance offers in Peninsular Malaysia."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_province_locations, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.furnituredirect.com.my"
LISTING = BASE + "/product-category/stock-clearance/"
CODES = ["geonames:" + n for n in ("1733035","1733036","1733037","1733040","1733041","1733042","1733043","1733044","1733046","1733047","1733048","1733049","1996552")]
REGIONS = set("KUL SGR JHR KDH MLK NSN KTN PHG PNG PRK PLS TRG PJY".split())
REVIEWED = {
    "211775": ("hogan-1-drawer-bedside-table-white", "HEAGAN BST-WHITE",
               "[Online Exclusive] HOGAN 1 Drawer Bedside Table-White", "ELVINA HOME", "HOGAN-BEDSIDE-2.jpg",
               "HOGAN 1 Drawer Bedside Table - White (online; self-assembly; delivery extra)"),
    "213085": ("myer-29-swivel-bar-chair-black", "BS 117-BLACK",
               '[Online Exclusive] MYER 29" Swivel Bar Chair-Black', "NEXT", "MYER-STOOL-6.jpg",
               "MYER 29-inch Swivel Bar Chair - Black (one chair; online; delivery extra; photo illustrative)"),
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Furniture Direct redirected; review required")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=12) as r:
        data = r.read(1000001)
        if r.status != 200 or r.geturl() != url or len(data) > 1000000:
            raise ValueError("Furniture Direct unexpected URL/size")
        return data.decode("utf-8")


def _one(rows):
    if len(rows) != 1:
        raise ValueError("Furniture Direct missing or ambiguous evidence")
    return rows[0]


def _prices(body):
    def price(tag):
        raw = _one(re.findall(r'<'+tag+r' aria-hidden="true">(.*?)</'+tag+r'>', body, re.S))
        visible = unescape(re.sub(r"<[^>]+>", "", raw)).strip()
        m = re.fullmatch(r"RM\s+([0-9,]+\.[0-9]{2})", visible)
        if not m:
            raise ValueError("Furniture Direct malformed visible price")
        return Decimal(m[1].replace(",", ""))
    return price("del"), price("ins")


class MyFurnitureDirectAdapter:
    name = "my_furniture_direct"
    country = "MY"
    retailer = "Furniture Direct"
    catalog_id = "furniture-direct-my-peninsular-clearance"
    max_items = 2

    def parse(self, listing, detail, ident, locations, stamp):
        slug, sku, name, brand, image_name, label = REVIEWED[ident]
        pdp = BASE + "/product/" + slug + "/"
        image = BASE + "/wp-content/uploads/2026/10/" + image_name
        cards = re.split(r'(?=<div class="wd-product wd-col\b)', listing)
        matches = [c for c in cards if re.match(r'<div class="wd-product wd-col[^>]*data-id="'+ident+r'"[^>]*>', c)]
        if not matches:
            return None
        card = _one(matches)
        classes = card.split('"', 2)[1].split()
        if not {"instock","sale","purchasable","product-type-simple","product_cat-stock-clearance"} <= set(classes):
            return None
        if f'href="{pdp}"' not in card or f'data-product_sku="{sku}"' not in card:
            raise ValueError("Furniture Direct listing identity changed")
        old, current = _prices(_one(re.findall(r'<span class="price">(.*?)</ins>', card, re.S)) + "</ins>")
        if not 0 < current < old or (old-current)*100 < old*5:
            return None
        if _prices(_one(re.findall(r'<p class="price">(.*?)</p>', detail, re.S))) != (old,current):
            raise ValueError("Furniture Direct visible price mismatch")
        graph = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S):
            j = json.loads(raw)
            if isinstance(j,dict):
                graph.extend(j.get("@graph", []))
        p = _one([p for p in graph if p.get("@type") == "Product"])
        if (p.get("name"),p.get("sku"),p.get("url"),p.get("brand",{}).get("name"),p.get("image",{}).get("@id")) != (name,sku,pdp,brand,pdp+"#primaryimage"):
            raise ValueError("Furniture Direct product identity changed")
        img = _one([i for i in graph if i.get("@id")==pdp+"#primaryimage"])
        if img.get("url") != image or img.get("contentUrl") != image:
            raise ValueError("Furniture Direct image changed")
        o = _one(p.get("offers",[]))
        if o.get("availability") != "https://schema.org/InStock":
            return None
        if o.get("url") != pdp or o.get("seller",{}).get("@id") != BASE+"/#organization":
            raise ValueError("Furniture Direct seller changed")
        specs = o.get("priceSpecification",[])
        if len(specs)!=2 or specs[0].get("priceType") is not None or specs[1].get("priceType") != "https://schema.org/ListPrice" or any(s.get("priceCurrency")!="MYR" or s.get("@type")!="UnitPriceSpecification" for s in specs) or (Decimal(str(specs[1]["price"])),Decimal(str(specs[0]["price"]))) != (old,current):
            raise ValueError("Furniture Direct structured price mismatch")
        dst = [d for s in o.get("shippingDetails",[]) for d in s.get("shippingDestination",[])]
        if len(dst)!=len(REGIONS) or any(d.get("addressCountry")!="MY" or d.get("@type")!="DefinedRegion" for d in dst) or {d.get("addressRegion") for d in dst} != REGIONS:
            raise ValueError("Furniture Direct delivery scope changed")
        if not re.search(r'<p class="stock in-stock[^"]*">[1-9][0-9]* in stock</p>',detail) or not re.search(r'<button type="submit" name="add-to-cart" value="'+ident+r'" class="single_add_to_cart_button button alt">',detail):
            return None
        return CrawledOffer(id="obs24-furniture-direct-my-"+ident,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
            product_name=label,normal_price=f"{old:.2f}",promo_price=f"{current:.2f}",currency="MYR",image_url=image,source_url=pdp,observed_at=stamp,brand=brand,locations=locations)

    def fetch(self, root, today):
        locations = canonical_province_locations(root,self.country,CODES)
        row = _one([e for e in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if e["id"]==self.catalog_id])
        if row.get("url")!=LISTING or row.get("locations")!=locations:
            raise ValueError("Furniture Direct catalog scope changed")
        prior = json.loads((root/"pretio/promos/highlights/global/MY.json").read_bytes())["items"]
        if any(i["catalog_id"]==self.catalog_id and (i["id"] not in {"obs24-furniture-direct-my-"+n for n in REVIEWED} or i["locations"]!=locations) for i in prior):
            raise ValueError("Furniture Direct unreviewed prior product")
        listing = _get(LISTING)
        offers = []
        for ident,(slug,*_) in REVIEWED.items():
            sleep(1)
            row = self.parse(listing,_get(BASE+"/product/"+slug+"/"),ident,locations,utc_now_iso())
            if row:
                sleep(1)
                if not _image_live(row.image_url):
                    raise ValueError("Furniture Direct image unavailable")
                offers.append(row)
        return offers
