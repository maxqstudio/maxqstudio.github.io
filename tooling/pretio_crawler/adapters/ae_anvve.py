"""Refresh reviewed Anvve Dubai online sale items; exact single variants only."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://anvve.com"
LISTING = BASE + "/collections/sale"
LOCATION = {"type":"city","country_code":"AE","country":"United Arab Emirates",
            "province_code":"geonames:292224","province":"Dubai","city_code":"geonames:292223","city":"Dubai"}
REVIEWED = {
    "organic-bitter-orange-marmalade-305g": ("46525324427366", "Organic bitter Orange Marmalade 305g",
        "LoRUSSo", "305 g", "Organic_bitter_Orange_Marmalade_305g.png"),
    "epleblomsten-apple-raspberry-juice-750ml": ("46525317578854", "EPLEBLOMSTEN Apple & Raspberry Juice - Refreshing Fruit Drink, 750ml",
        "Nordic Essence", "750 ml", "EPLEBLOMSTEN_Apple_Raspberry_juice_750ml.jpg"),
    "apple-and-raspberry-juice-250ml": ("46525316825190", "Apple and Raspberry Juice 250ml online",
        "Nordic Essence", "250 ml", "Apple_and_Raspberry_Juice.jpg"),
}


def _one(values):
    if len(values) != 1:
        raise ValueError("Anvve missing or ambiguous field")
    return values[0]


def _text(raw):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", raw)).split())


def _money(label, text):
    return Decimal(_one(re.findall(label+r"\s+AED\s+([0-9]+\.[0-9]{2})",text)))


class AeAnvveAdapter:
    name="ae_anvve"
    country="AE"
    catalog_id="anvve-ae-dubai-online-promotions"
    retailer="Anvve"
    max_items=len(REVIEWED)

    def parse(self, listing, detail, slug, observed):
        variant,name,brand,size,filename=REVIEWED[slug]
        path="/products/"+slug
        url=BASE+path+"?variant="+variant
        cards=[s for s in re.findall(r"<product-card\b[^>]*>.*?</product-card>",listing,re.S)
               if f'href="{path}"' in s]
        if not cards:
            return None
        card=_text(_one(cards))
        if name not in card or brand not in card or "Add to cart" not in card or "Sold out" in card:
            return None
        current=_money("Sale price",card); regular=_money("Regular price",card)
        docs=[json.loads(s) for s in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',detail,re.S)]
        d=_one([d for d in docs if isinstance(d,dict) and d.get("@type")=="Product" and d.get("@id")==path+"#product"])
        if (d.get("name")!=name or d.get("url")!=BASE+path or d.get("brand",{}).get("name")!=brand):
            raise ValueError("Anvve product identity changed")
        offer=d.get("offers",{})
        if offer.get("url")!=url or offer.get("priceCurrency")!="AED" or Decimal(str(offer["price"]))!=current:
            raise ValueError("Anvve wrong variant or price")
        if offer.get("availability")!="http://schema.org/InStock":
            return None
        if not re.search(r'<input type="hidden" name="id" value="'+variant+r'">',detail):
            raise ValueError("Anvve selected variant uncertain")
        prices=[_text(s) for s in re.findall(r'<price-list class="price-list price-list--product">(.*?)</price-list>',detail,re.S)]
        if not prices or any(_money("Sale price",p)!=current or _money("Regular price",p)!=regular for p in prices):
            raise ValueError("Anvve listing and detail prices disagree")
        if "Across Dubai, Sharjah & Abu Dhabi" not in _text(detail):
            raise ValueError("Anvve delivery coverage unverified")
        image=d.get("image","")
        if not re.fullmatch(re.escape(BASE+"/cdn/shop/files/"+filename)+r"\?v=[0-9]+&width=1920",image):
            raise ValueError("Anvve product image changed")
        if not (regular>current>0 and (regular-current)*100>=regular*5):
            return None
        return CrawledOffer(id="obs24-anvve-"+variant,catalog_id=self.catalog_id,retailer=self.retailer,country="AE",
            brand=brand, package_size=size,product_name=name+" (Dubai online; delivery extra where applicable)",
            normal_price=f"{regular:.2f}",promo_price=f"{current:.2f}",currency="AED",source_url=url,image_url=image,
            observed_at=observed,locations=[LOCATION.copy()])

    def fetch(self,root,today):
        rows=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        c=_one([r for r in rows if r["id"]==self.catalog_id])
        if c.get("url")!=LISTING or c.get("locations")!=[LOCATION]:
            raise ValueError("Anvve catalog scope changed")
        listing=http_get_text(LISTING);result=[]
        for slug,(variant,*_) in REVIEWED.items():
            time.sleep(1.1)
            item=self.parse(listing,http_get_text(BASE+"/products/"+slug+"?variant="+variant),slug,utc_now_iso())
            if item:
                time.sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Anvve product image unavailable")
                result.append(item)
        return result
