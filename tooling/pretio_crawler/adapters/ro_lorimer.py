"""Refresh individually reviewed LORIMER monthly discounts in Pașcani."""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import Request, urlopen

from ..models import CrawledOffer, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://lorimermarket.ro"
LISTING = BASE + "/promotii/"
LOCATION = {"type":"city","country_code":"RO","country":"Romania","province_code":"geonames:675809",
            "province":"Iași County","city_code":"geonames:6945426","city":"Paşcani"}
MONTHS = {name: i for i, name in enumerate(
    "ianuarie februarie martie aprilie mai iunie iulie august septembrie octombrie noiembrie decembrie".split(), 1)}
# Restrict automation to exact reviewed individual SKUs, packaging and images.
REVIEWED = {
    "8005121214437": ("divella-biscuiti-ca-cao", "DIVELLA BISCUIȚI CA CAO", "400G", "divella-ca-cao.png", "Divella Cà Cao biscuiți 400 g", "Divella", "400 g"),
    "5902802540225": ("luxia-hartie-copt-siliconata", "LUXIA HÂRTIE COPT SILICONATĂ", "10 COLI", "hartie-copt.png", "Luxia hârtie copt siliconată 10 coli", "Luxia", "10 coli"),
    "5941300011851": ("boromir-cozonac-cacao-rahat", "BOROMIR COZONAC CACAO & RAHAT", "500G", "cozonac-rahat.png", "Boromir cozonac cacao & rahat 500 g", "Boromir", "500 g"),
    "4014400400007": ("toffifee-bomboane", "TOFFIFEE BOMBOANE", "125G", "BOMB.TOFFIFEE-125G.png", "Toffifee bomboane 125 g", "Toffifee", "125 g"),
    "5997347541318": ("mogyi-porumb-unt", "MOGYI PORUMB UNT", "170G", "popcorn-unt.png", "Mogyi popcorn unt 170 g", "Mogyi", "170 g"),
}


def _page(url):
    with urlopen(Request(url, headers={"User-Agent":"PretioCrawler/1.0","Accept-Encoding":"identity"}), timeout=12) as r:
        if r.status != 200 or r.geturl() != url:
            raise ValueError("Lorimer URL changed")
        raw = r.read(1_500_001)
    if len(raw) > 1_500_000:
        raise ValueError("Lorimer page exceeds bound")
    return raw.decode("utf-8")


def _one(pattern, page):
    matches = re.findall(pattern, page, re.S)
    if len(matches) != 1:
        raise ValueError("Lorimer missing or ambiguous evidence")
    return matches[0]


def _dates(home):
    m = _one(r"(?i)Oferte valabile în perioada\s+(\d{1,2}) ([a-z]+) (\d{4})\s*[-–]\s*(\d{1,2}) ([a-z]+) (\d{4}),\s*în limita stocului disponibil\.",home)
    a,b,c,d,e,f=m
    start,end=date(int(c),MONTHS[b.lower()],int(a)),date(int(f),MONTHS[e.lower()],int(d))
    if not 0 <= (end-start).days <= 62:
        raise ValueError("Lorimer campaign interval invalid")
    return start,end


def _money(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d{1,6}\.\d{2}",value):
        raise ValueError("Lorimer invalid RON price")
    return Decimal(value)


class RoLorimerAdapter:
    name = "ro_lorimer"
    country = "RO"
    catalog_id = "lorimer-ro-pascani-promotii"
    retailer = "LORIMER"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, sku, start, end, observed):
        slug,title,quantity,filename,name,brand,size=REVIEWED[sku]
        url=BASE+"/product/"+slug+"/"
        if f'href="{url}"' not in listing:
            return None
        products=[p for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',detail,re.S)
                  for p in json.loads(raw).get("@graph",[]) if p.get("@type")=="Product"]
        if len(products)!=1:
            raise ValueError("Lorimer ambiguous product")
        p=products[0]
        image=p.get("image")
        if (p.get("url")!=url or p.get("@id")!=url+"#product" or p.get("sku")!=sku
            or unescape(p.get("name",""))!=title or p.get("description")!="CANTITATE: "+quantity
            or not isinstance(image,str) or not re.fullmatch(re.escape(BASE)+r"/wp-content/uploads/\d{4}/\d{2}/"+re.escape(filename),image)):
            raise ValueError("Lorimer product identity changed")
        offers=p.get("offers",[])
        if len(offers)!=1:
            raise ValueError("Lorimer ambiguous offer")
        o=offers[0]
        if o.get("url")!=url or o.get("priceCurrency")!="RON" or o.get("seller",{}).get("name")!="LORIMER Supermarket »" or o.get("seller",{}).get("url")!=BASE:
            raise ValueError("Lorimer offer identity changed")
        if o.get("availability")!="https://schema.org/InStock":
            return None
        specs=o.get("priceSpecification",[])
        old=[s for s in specs if s.get("priceType")=="https://schema.org/ListPrice"]
        new=[s for s in specs if "priceType" not in s]
        if len(old)!=1 or len(new)!=1 or len(specs)!=2:
            return None
        if any(s.get("priceCurrency")!="RON" or s.get("@type")!="UnitPriceSpecification" for s in old+new):
            raise ValueError("Lorimer price currency mismatch")
        normal,promo=_money(old[0]["price"]),_money(new[0]["price"])
        # Use the main product summary, not arbitrary related-product del/ins.
        h1,prices=_one(r'<h1 class="product_title entry-title">([^<]+)</h1>\s*<p class="price">(.*?)</p>',detail)
        if unescape(h1)!=title or "Reducerea se aplică de la" in detail[detail.index(h1):detail.index(h1)+2500]:
            raise ValueError("Lorimer visible title or quantity condition changed")
        for tag,expected in (("del",normal),("ins",promo)):
            got=_one(r'<'+tag+r'[^>]*><span[^>]*><bdi>([0-9]+,[0-9]{2})&nbsp;<span[^>]*>lei</span></bdi></span></'+tag+r'>',prices)
            if _money(got.replace(",","."))!=expected:
                raise ValueError("Lorimer displayed price mismatch")
        if _money(o["price"])!=promo or 'href="'+BASE+'/product-category/promotii-lunare/" rel="tag"' not in detail:
            raise ValueError("Lorimer promo category or price changed")
        if not normal>promo>0 or (normal-promo)*100<normal*5:
            return None
        return CrawledOffer(id="lorimer-ro-"+sku,catalog_id=self.catalog_id,retailer=self.retailer,country="RO",
            product_name=name+" (Pașcani; în limita stocului)",normal_price=f"{normal:.2f}",promo_price=f"{promo:.2f}",
            currency="RON",source_url=url,image_url=image,observed_at=observed,brand=brand,package_size=size,
            barcode=sku if sku in {"8005121214437", "5902802540225", "5941300011851"} else None,
            locations=[LOCATION.copy()],valid_from=start.isoformat(),valid_until=end.isoformat())

    def fetch(self, root, today):
        catalog=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows=[r for r in catalog["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=[LOCATION]:
            raise ValueError("Lorimer catalog scope changed")
        feed=json.loads((root/"pretio/promos/highlights/global/RO.json").read_bytes())
        if any(r["catalog_id"]==self.catalog_id and (r["id"] not in {"lorimer-ro-"+s for s in REVIEWED} or r["locations"]!=[LOCATION]) for r in feed["items"]):
            raise ValueError("Lorimer unreviewed prior item")
        start,end=_dates(_page(BASE+"/"))
        if not start<=today<=end:
            return []
        sleep(1)
        listing=_page(LISTING)
        result=[]
        for sku, (slug,*_) in REVIEWED.items():
            url=BASE+"/product/"+slug+"/"
            if f'href="{url}"' not in listing:
                continue
            sleep(1)
            row=self.parse(listing,_page(url),sku,start,end,utc_now_iso())
            if row:
                if not _image_live(row.image_url):
                    raise ValueError("Lorimer individual image unavailable")
                result.append(row)
        return result
