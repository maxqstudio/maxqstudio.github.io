"""Refresh three reviewed Luxury Living Namibia offers using obs24 validity."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://luxurylivingnamibia.com"
LISTING = BASE + "/sale/"
LOCATION = {"type": "country", "country_code": "NA", "country": "Namibia"}
REVIEWED = (
    ("THRW263", "14722", "amanda-wild-dove-throw", "Amanda Biome Wild Dove Throw",
     "Amanda Biome Wild Dove Throw 200 × 230 cm", "2025/07/Wild-Dove.webp", None),
    ("MR015", "11179", "lily-floating-box-grey", "Lily Floating Box Mirror - Grey",
     "Lily Floating Box Mirror – Grey", "2022/06/Mirror-Lily-Floating-Box1.jpg", None),
    ("BSKT023", "11220", "rafiki-basket-set-white-wash", "Rafiki Basket Set - White Wash",
     "Rafiki Basket Set – White Wash (set of 2)", "2022/07/Basket-Rafiki-White-Wash.jpg", 2),
)


def _one(values):
    if len(values) != 1:
        raise ValueError("Luxury Living missing/ambiguous source field")
    return values[0]


def _money(value):
    if not re.fullmatch(r"[0-9]+\.[0-9]{2}", str(value)):
        raise ValueError("Luxury Living malformed structured price")
    return Decimal(str(value))


def _visible_prices(box):
    box = unescape(box)
    if "<del" not in box or "<ins" not in box:
        raise ValueError("Luxury Living missing crossed price")
    values = []
    for prefix in ("Original price was", "Current price is"):
        raw = _one(re.findall(re.escape(prefix)+r": N\$\s*([0-9]+(?:,[0-9]{3})*\.[0-9]{2})\.", box))
        values.append(_money(raw.replace(",", "")))
    return tuple(values)


class NaLuxuryLivingAdapter:
    name = "na_luxuryliving"
    country = "NA"
    catalog_id = "luxury-living-na-sale"
    retailer = "Luxury Living Namibia"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, row, observed):
        sku,pid,slug,title,label,img,count = row
        url = BASE+"/product/"+slug+"/"
        image = BASE+"/wp-content/uploads/"+img
        cards = [(attrs,body) for attrs,body in re.findall(r'<li class="([^"]*\bproduct type-product\b[^"]*)">(.*?)</li>', listing, re.S)
                 if "post-"+pid in attrs.split()]
        attrs, card = _one(cards)
        if (not {"instock","sale","purchasable","product-type-simple"} <= set(attrs.split())
                or f'href="{url}"' not in card or f'data-product_id="{pid}"' not in card
                or f'data-product_sku="{sku}"' not in card):
            raise ValueError("Luxury Living sale listing identity or stock changed")
        listing_price = _visible_prices(card)
        products = []
        for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', detail,re.S):
            doc = json.loads(raw)
            if isinstance(doc,dict):
                products.extend(p for p in doc.get("@graph",[doc]) if isinstance(p,dict) and p.get("@type")=="Product")
        p = _one(products)
        if (p.get("name"),p.get("sku"),p.get("url"),p.get("@id"),p.get("image")) != (title,sku,url,url+"#product",image):
            raise ValueError("Luxury Living reviewed product identity/image changed")
        if count == 2 and "Set of 2 baskets." not in p.get("description",""):
            raise ValueError("Luxury Living basket set quantity changed")
        offer = _one(p.get("offers",[]))
        if (offer.get("@type")!="Offer" or offer.get("url")!=url
                or offer.get("seller")!={"@type":"Organization","name":self.retailer,"url":BASE}
                or offer.get("availability")!="http://schema.org/InStock"):
            raise ValueError("Luxury Living seller or stock changed")
        stock = _one(re.findall(r'<p class="stock in-stock">([0-9]+) in stock</p>', detail))
        if int(stock)<=0 or f'name="add-to-cart" value="{pid}" class="single_add_to_cart_button button alt"' not in detail:
            raise ValueError("Luxury Living purchase availability uncertain")
        box = _one(re.findall(r'<p class="price">(.*?)</p>', detail,re.S))
        normal,promo = _visible_prices(box)
        specs = offer.get("priceSpecification",[])
        regular_spec = _one([s for s in specs if s.get("priceType")=="https://schema.org/ListPrice"])
        promo_spec = _one([s for s in specs if "priceType" not in s])
        if (len(specs)!=2 or any(s.get("@type")!="UnitPriceSpecification" or s.get("priceCurrency")!="NAD"
                                or s.get("valueAddedTaxIncluded") is not True for s in specs)
                or (_money(regular_spec.get("price")),_money(promo_spec.get("price"))) != (normal,promo)
                or listing_price != (normal,promo)):
            raise ValueError("Luxury Living listing, visible and structured price mismatch")
        if not (normal>promo>0 and (normal-promo)*100>=normal*5):
            return None
        # Templated WooCommerce priceValidUntil is not a visible promotion end date.
        return CrawledOffer(id="obs24-luxuryliving-na-"+sku.lower(),catalog_id=self.catalog_id,
                            retailer=self.retailer,country="NA",product_name=label+" (online; check delivery and stock)",
                            normal_price=f"{normal:.2f}",promo_price=f"{promo:.2f}",currency="NAD",
                            image_url=image,source_url=url,observed_at=observed,locations=[LOCATION.copy()],pack_count=count)

    def fetch(self,root,today):
        catalog=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        entry=_one([r for r in catalog["items"] if r["id"]==self.catalog_id])
        if entry.get("url")!=LISTING or entry.get("locations")!=[LOCATION]:
            raise ValueError("Luxury Living catalog scope changed")
        feed=json.loads((root/"pretio/promos/highlights/global/NA.json").read_bytes())
        for old in feed["items"]:
            if old["catalog_id"]==self.catalog_id and (old["id"] not in {"obs24-luxuryliving-na-"+r[0].lower() for r in REVIEWED}
                    or old["locations"]!=[LOCATION]):
                raise ValueError("Luxury Living unreviewed prior item")
        home=http_get_text(BASE+"/")
        if "anywhere in Namibia" not in home:
            raise ValueError("Luxury Living countrywide delivery claim changed")
        time.sleep(1.1)
        listing=http_get_text(LISTING)
        result=[]
        for row in REVIEWED:
            time.sleep(1.1)
            item=self.parse(listing,http_get_text(BASE+"/product/"+row[2]+"/"),row,utc_now_iso())
            if item is None:
                raise ValueError("Luxury Living partial group changed; reconcile before replacing")
            time.sleep(1.1)
            if not _image_live(item.image_url):
                raise ValueError("Luxury Living image unavailable")
            result.append(item)
        return result
