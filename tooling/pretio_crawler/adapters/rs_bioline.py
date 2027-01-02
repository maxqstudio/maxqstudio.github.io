"""Refresh two reviewed Bioline grocery offers using public retailer pages."""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://bioline.rs"
LISTING = BASE + "/c/zdrava-hrana-akcija/"
SOURCE_AGENT = "PretioCatalogReader/1.0 (+https://maxqstudio.dev/pretio/catalog/)"
REVIEWED = {
    "9138": ("53986","coko-smokvica-frutecco-200-g","Čoko smokvica Frutecco 200 g","2026/12/9138.webp","Frutecco","200 g"),
    "8570": ("45868","kikiriki-pasta-1kg-bioland","Kikiriki pasta Bioland 1 kg","2025/11/kikiriki-1-kg.webp","Bioland","1 kg"),
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Bioline redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url,headers={"User-Agent":SOURCE_AGENT,"Accept":"text/html"}),timeout=12) as r:
        data=r.read(1000001)
        if r.status!=200 or r.geturl()!=url or len(data)>1000000:
            raise ValueError("Bioline unexpected URL or response")
        return data.decode("utf-8")


def _one(rows):
    if len(rows)!=1:
        raise ValueError("Bioline missing or ambiguous evidence")
    return rows[0]


def _prices(body):
    def parse(tag):
        raw=_one(re.findall(r'<'+tag+r' aria-hidden="true">(.*?)</'+tag+r'>',body,re.S))
        visible=unescape(re.sub(r"<[^>]+>","",raw)).strip()
        m=re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{3})*|[0-9]+),([0-9]{2})\s+rsd",visible)
        if not m:
            raise ValueError("Bioline malformed RSD price")
        return Decimal(m[1].replace(".","")+"."+m[2])
    return parse("del"),parse("ins")


class RsBiolineAdapter:
    name = "rs_bioline"
    country = "RS"
    retailer = "Bioline"
    catalog_id = "bioline-rs-akcija"
    max_items = 2

    def parse(self, listing, detail, sku, loc, today, stamp):
        ident,slug,name,filename,brand,size=REVIEWED[sku]
        pdp=BASE+"/p/"+slug+"/"
        image=BASE+"/wp-content/uploads/"+filename
        cards=re.split(r'(?=<div class="product-grid-item\b)',listing)
        matches=[c for c in cards if re.match(r'<div class="product-grid-item[^>]*data-id="'+ident+r'"[^>]*>',c)]
        if not matches:
            return None
        card=_one(matches)
        if not {"instock","sale","purchasable","product-type-simple","product_cat-zdrava-hrana-akcija"} <= set(card.split('"',2)[1].split()):
            return None
        if f'href="{pdp}"' not in card or f'data-product_sku="{sku}"' not in card or name not in unescape(card):
            raise ValueError("Bioline listing identity changed")
        old,current=_prices(_one(re.findall(r'<span class="price">(.*?)</ins>',card,re.S))+"</ins>")
        if not 0<current<old or (old-current)*100<old*5:
            return None
        if _prices(_one(re.findall(r'<p class="price">(.*?)</p>',detail,re.S)))!=(old,current):
            raise ValueError("Bioline visible price mismatch")
        graph=[]
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',detail,re.S):
            j=json.loads(raw)
            if isinstance(j,dict):
                graph.extend(j.get("@graph",[j]))
        p=_one([j for j in graph if j.get("@type")=="Product"])
        if (p.get("name"),p.get("url"),p.get("sku"),p.get("image"))!=(name,pdp,sku,image):
            raise ValueError("Bioline structured identity changed")
        if p.get("brand") is not None and p["brand"].get("name")!=brand:
            raise ValueError("Bioline brand changed")
        o=_one(p.get("offers",[]))
        if o.get("availability")!="https://schema.org/InStock":
            return None
        if (o.get("url"),o.get("priceCurrency"),Decimal(str(o.get("price"))),o.get("seller",{}).get("name"),o.get("seller",{}).get("url"))!=(pdp,"RSD",current,"Bioline",BASE):
            raise ValueError("Bioline structured offer mismatch")
        specs=o.get("priceSpecification",[])
        if len(specs)!=2 or specs[0].get("priceType") is not None or specs[1].get("priceType")!="https://schema.org/ListPrice" or any(s.get("@type")!="UnitPriceSpecification" or s.get("priceCurrency")!="RSD" for s in specs) or (Decimal(str(specs[1]["price"])),Decimal(str(specs[0]["price"])))!=(old,current):
            raise ValueError("Bioline structured comparison mismatch")
        end=o.get("priceValidUntil")
        if not isinstance(end,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",end) or specs[0].get("validThrough")!=end:
            raise ValueError("Bioline missing or conflicting sale expiry")
        if date.fromisoformat(end)<today:
            return None
        if not re.search(r'<button type="submit" name="add-to-cart" value="'+ident+r'" class="single_add_to_cart_button button alt">',detail):
            return None
        return CrawledOffer(id="bioline-rs-"+sku,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
                            product_name=name+" (online; dostava se obračunava)",normal_price=f"{old:.2f}",promo_price=f"{current:.2f}",currency="RSD",
                            image_url=image,source_url=pdp,observed_at=stamp,brand=brand,package_size=size,valid_until=end,locations=loc)

    def fetch(self, root, today):
        loc=canonical_country_location(root,self.country)
        row=_one([r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"]==self.catalog_id])
        if row.get("url")!=LISTING or row.get("locations")!=loc:
            raise ValueError("Bioline catalog scope changed")
        prior=json.loads((root/"pretio/promos/highlights/global/RS.json").read_bytes())["items"]
        if any(r["catalog_id"]==self.catalog_id and (r["id"] not in {"bioline-rs-"+n for n in REVIEWED} or r["locations"]!=loc) for r in prior):
            raise ValueError("Bioline unreviewed prior product")
        if "pouzdanu dostavu širom zemlje" not in _get(BASE+"/"):
            raise ValueError("Bioline delivery scope changed")
        sleep(1)
        listing=_get(LISTING)
        offers=[]
        for sku,(ident,slug,*_) in REVIEWED.items():
            sleep(1)
            offer=self.parse(listing,_get(BASE+"/p/"+slug+"/"),sku,loc,today,utc_now_iso())
            if offer is None and not re.search(r'<div class="product-grid-item[^>]*data-id="'+ident+r'"[^>]*>',listing):
                # Pagination can hide an item; do not replace an unexpired prior
                # observation merely because it is absent from this page.
                for old in prior:
                    if old["id"]=="bioline-rs-"+sku and old["catalog_id"]==self.catalog_id and old.get("valid_until") and date.fromisoformat(old["valid_until"])>=today:
                        offers.append(CrawledOffer(country=self.country,**old))
            if offer:
                sleep(1)
                if not _image_live(offer.image_url):
                    raise ValueError("Bioline image unavailable")
                offers.append(offer)
        return offers
