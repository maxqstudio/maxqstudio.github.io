"""Revalidate two reviewed Mazmoon products, cash prices and national delivery."""
from __future__ import annotations

import json
import re
from html import unescape
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, canonical_country_location, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://mazmoon.app"
LISTING = BASE + "/en/deals"
DELIVERY = BASE + "/en/delivery"
TERMS = BASE + "/en/terms"
CDN = "https://pub-c310d85336014ecdb01133e1611411b3.r2.dev/dev-jum3a/products/"
REVIEWED = (
    ("enzo-en1117", "ENZO EN1117 Waxing machine, White", "EN1117", "ENZO"),
    ("midea-s8", "Midea S8+ Robot Vacuum with Station", "S8+", "MIDEA"),
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Mazmoon redirect requires review")


def _get(url):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent":USER_AGENT,"Accept":"text/html"}), timeout=12) as r:
        data = r.read(1000001)
        if r.status != 200 or r.geturl() != url or len(data)>1000000:
            raise ValueError("Mazmoon unexpected URL/response size")
        return data.decode("utf-8")


def _one(rows):
    if len(rows)!=1:
        raise ValueError("Mazmoon missing or ambiguous evidence")
    return rows[0]


def _visible(html):
    no_scripts=re.sub(r"<(script|style)\b.*?</\1>"," ",html,flags=re.S|re.I)
    return re.sub(r"\s+"," ",unescape(re.sub(r"<[^>]+>"," ",no_scripts))).strip()


def _listing_prices(listing, row):
    slug,name,sku,brand=row
    cards=[c for c in re.findall(r'<article data-mz-product=.*?</article>',listing,re.S) if f'href="/en/p/{slug}"' in c]
    if not cards:
        return None
    card=_one(cards)
    if f'>{name}</a>' not in card:
        raise ValueError("Mazmoon listing identity changed")
    now=int(_one(re.findall(r'<span class="text-\[15px\] truncate font-extrabold leading-tight text-primary">([0-9,]+) IQD</span>',card)).replace(",",""))
    old=int(_one(re.findall(r'<span class="text-xs truncate leading-snug text-muted line-through decoration-muted/70">([0-9,]+) IQD</span>',card)).replace(",",""))
    return old,now


class IqMazmoonAdapter:
    name="iq_mazmoon"
    country="IQ"
    retailer="Mazmoon"
    catalog_id="mazmoon-iq-deals"
    max_items=len(REVIEWED)

    def parse(self, listing, detail, row, loc, stamp):
        slug,name,sku,brand=row
        prices=_listing_prices(listing,row)
        if prices is None:
            return None
        old,now=prices
        u=BASE+"/en/p/"+slug;image=CDN+slug+"/1.jpg"
        products=[]
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',detail,re.S):
            p=json.loads(raw)
            if isinstance(p,dict) and p.get("@type")=="Product":
                products.append(p)
        p=_one(products);o=p.get("offers",{});spec=o.get("priceSpecification",{})
        if (p.get("name"),p.get("sku"),p.get("url"),p.get("brand",{}).get("name"))!=(name,sku,u,brand) or not p.get("image") or p["image"][0]!=image:
            raise ValueError("Mazmoon product identity/image changed")
        if (o.get("url")!=u or o.get("priceCurrency")!="IQD" or o.get("price")!=now
            or spec.get("priceCurrency")!="IQD" or spec.get("priceType")!="https://schema.org/StrikethroughPrice" or spec.get("price")!=old
            or o.get("itemCondition")!="https://schema.org/NewCondition" or o.get("seller",{}).get("@id")!=BASE+"/#store"
            or o.get("shippingDetails",{}).get("shippingDestination",{}).get("addressCountry")!="IQ"):
            raise ValueError("Mazmoon price, seller or scope changed")
        if o.get("availability")!="https://schema.org/InStock":
            return None
        visible=_visible(detail)
        if f"Model : {sku} ● In stock {now:,} IQD {old:,} IQD" not in visible or "Add to cart Buy now" not in visible:
            raise ValueError("Mazmoon visible PDP evidence changed")
        if not 0<now<old or (old-now)*100<old*5:
            return None
        return CrawledOffer(id="obs24-mazmoon-iq-"+slug,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
            product_name=name+" (online; excludes delivery; photo illustrative)",normal_price=str(old),promo_price=str(now),currency="IQD",
            image_url=image,source_url=u,observed_at=stamp,locations=loc,brand=brand)

    def fetch(self,root,today):
        loc=canonical_country_location(root,self.country)
        cat=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        row=_one([i for i in cat if i["id"]==self.catalog_id])
        if row.get("url")!=LISTING or row.get("locations")!=loc:
            raise ValueError("Mazmoon catalog scope changed")
        prior=json.loads((root/"pretio/promos/highlights/global/IQ.json").read_bytes())["items"]
        known={"obs24-mazmoon-iq-"+r[0] for r in REVIEWED}
        if any(i["catalog_id"]==self.catalog_id and (i["id"] not in known or i["locations"]!=loc) for i in prior):
            raise ValueError("Mazmoon unreviewed prior item")
        if "We deliver to every governorate in Iraq" not in _visible(_get(DELIVERY)):
            raise ValueError("Mazmoon delivery changed")
        sleep(1)
        if "All prices are in Iraqi dinars and include all fees except delivery" not in _visible(_get(TERMS)):
            raise ValueError("Mazmoon fees/price terms changed")
        sleep(1)
        listing=_get(LISTING);offers=[]
        for reviewed in REVIEWED:
            if _listing_prices(listing,reviewed) is None:
                continue
            sleep(1)
            offer=self.parse(listing,_get(BASE+"/en/p/"+reviewed[0]),reviewed,loc,utc_now_iso())
            if offer:
                if not _image_live(offer.image_url):
                    raise ValueError("Mazmoon image unavailable")
                offers.append(offer)
        # Do not replace a previously reviewed group on partial/ambiguous coverage.
        # The builder prunes observations at 24h independently.
        prior_ids={i["id"] for i in prior if i["catalog_id"]==self.catalog_id}
        if offers and prior_ids-{o.id for o in offers}:
            raise ValueError("Mazmoon partial refresh requires review")
        return offers
