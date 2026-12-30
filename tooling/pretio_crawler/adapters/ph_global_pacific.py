"""Reviewed Global Pacific Metro Manila single-piece chocolate promotions."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://globalpacific.store"
LISTING = BASE + "/collections/limited-time-offer"
LOCATION = {"type":"province","country_code":"PH","country":"Philippines",
            "province_code":"geonames:7521311","province":"National Capital Region"}
REVIEWED = {
    "beryls-bittersweet-chips-350gx12": ("9298290540842", "49251776397610", "BERBC350X12A-1",
        "BERYL'S BITTERSWEET CHIPS 350G", "BerylsBittersweetChocolatePremiumBakingChips350g.jpg"),
    "beryls-dark-chocolate-chunk-350gx12": ("9298291261738", "49251811721514", "BERDCC350X12A-1",
        "BERYL'S DARK CHOCOLATE CHUNK 350G", "BerylsDarkChocolatePremiumBakingChunks350g.jpg"),
}


def _one(values):
    if len(values) != 1:
        raise ValueError("Global Pacific missing or ambiguous field")
    return values[0]


def _text(s):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _money(label, text):
    match = _one(re.findall(label+r"\s*(?:From\s*)?₱([0-9,]+\.[0-9]{2})", text))
    return Decimal(match.replace(",", ""))


class PhGlobalPacificAdapter:
    name = "ph_global_pacific"
    country = "PH"
    catalog_id = "global-pacific-ph-metro-manila-promotions"
    retailer = "Global Pacific"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, slug, observed):
        product_id, variant_id, sku, name, filename = REVIEWED[slug]
        path = "/products/" + slug
        url = BASE + path + "?variant=" + variant_id
        cards = [m for m in re.findall(r"<product-card\b[^>]*>.*?</product-card>", listing,re.S)
                 if f'href="{path}"' in m]
        if not cards:
            return None
        card = _text(_one(cards))
        if name not in card or "Sold out" in card or "On sale" not in card:
            return None
        current = _money("Sale price",card)
        regular = _money("Regular price",card)
        docs = [json.loads(s) for s in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',detail,re.S)]
        doc = _one([d for d in docs if isinstance(d,dict) and d.get("@type") == "Product" and str(d.get("productID")) == product_id])
        if (doc.get("name") != name or doc.get("url") != BASE+path
                or doc.get("weight",{}).get("value") != 0.35 or doc.get("sku") != sku):
            raise ValueError("Global Pacific product identity changed")
        offer = _one([o for o in doc.get("offers",[]) if o.get("url") == url and o.get("sku") == sku])
        if offer.get("name") != "PER PIECE" or offer.get("priceCurrency") != "PHP" or Decimal(str(offer["price"])) != current:
            raise ValueError("Global Pacific variant or price mismatch")
        if offer.get("availability") != "https://schema.org/InStock":
            return None
        if not re.search(r'<div class="product" data-tags="[^"]*\bMETRO-MANILA\b[^"]*"',detail):
            raise ValueError("Global Pacific market scope changed")
        if not re.search(r'<input type="hidden" name="id" value="'+variant_id+r'">',detail):
            raise ValueError("Global Pacific selected variant uncertain")
        sections = re.findall(r'<price-list\b[^>]*class="price-list price-list--lg[^"]*"[^>]*>(.*?)</price-list>',detail,re.S)
        prices = _one([s for s in sections if f'form="product-form-{product_id}-' in s])
        if (_money("Sale price",_text(prices)) != current or _money("Regular price",_text(prices)) != regular):
            raise ValueError("Global Pacific listing/detail prices disagree")
        image = doc.get("image",{}).get("url","")
        if not re.fullmatch(re.escape(BASE+"/cdn/shop/files/"+filename)+r"\?v=[0-9]+&width=1024",image):
            raise ValueError("Global Pacific product image changed")
        if not (regular>current>0 and (regular-current)*100>=regular*5):
            return None
        # Shopify priceValidUntil is not an explicit campaign end date; use 24 h freshness.
        return CrawledOffer(id="obs24-global-pacific-"+sku.lower(),catalog_id=self.catalog_id,
            retailer=self.retailer,country="PH",brand="Beryl's",package_size="350 g",product_name=name+" (Metro Manila online; shipping extra)",
            normal_price=f"{regular:.2f}",promo_price=f"{current:.2f}",currency="PHP",source_url=url,image_url=image,
            observed_at=observed,locations=[LOCATION.copy()])

    def fetch(self,root,today):
        rows=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        row=_one([r for r in rows if r["id"]==self.catalog_id])
        if row.get("url")!=LISTING or row.get("locations")!=[LOCATION]:
            raise ValueError("Global Pacific catalog scope changed")
        listing=http_get_text(LISTING)
        result=[]
        for slug,(_,variant,*_) in REVIEWED.items():
            time.sleep(1.1)
            item=self.parse(listing,http_get_text(BASE+"/products/"+slug+"?variant="+variant),slug,utc_now_iso())
            if item:
                time.sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Global Pacific product image unavailable")
                result.append(item)
        return result
