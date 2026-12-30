"""Refresh reviewed Güzel Ada Gıda national online campaign offers."""
import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from ..models import CrawledOffer, USER_AGENT, utc_now_iso

BASE = "https://guzelgida.com"
LISTING = BASE + "/shop"
LOCATION = {"type":"country","country_code":"TR","country":"Turkey"}
RETAILER = "Güzel Ada Gıda"
REVIEWED = {
    "8681161477904": ("60-gr-organik-tane-beyaz-biber","Organik Tane Beyaz Biber 60 Gr","45091103375515","60 g","Beyaz_Biberr.jpg?v=1751638565&width=1920"),
    "8681161477867": ("organik-alic-sirkesi-500-ml","Organik Alıç Sirkesi 500 Ml","45091109896347","500 ml","Alic_Sirke_600_1400_1400.jpg?v=1751638488&width=1920"),
    "8681161477287": ("organik-elma-sirkesi-500-ml","Organik Elma Sirkesi 500 Ml","45091109863579","500 ml","Elma_Sirke_600_1400_1400_c5b6168b-c894-4729-aa55-25787de84140.jpg?v=1751638489&width=1920"),
}

def _page(url):
    with urlopen(Request(url,headers={"User-Agent":USER_AGENT}),timeout=15) as r:
        raw=r.read(2_000_001)
        if r.status!=200 or r.geturl()!=url or len(raw)>2_000_000:
            raise ValueError("Güzel response or URL changed")
    return raw.decode("utf-8")

def _image_live(url):
    with urlopen(Request(url,headers={"User-Agent":USER_AGENT,"Accept":"image/*"}),timeout=10) as r:
        return r.status==200 and r.geturl()==url and r.headers.get_content_type()=="image/jpeg" and r.read(3)==b"\xff\xd8\xff"

def _price(page,tag,cls):
    values=re.findall(r'<'+tag+r' class="price__'+cls+r'">\s*([0-9,]+\.[0-9]{2})TL\s*</'+tag+'>',page)
    if len(values)!=1:
        raise ValueError("Güzel exact displayed price missing")
    return Decimal(values[0].replace(",",""))

class TrGuzelAdapter:
    name="tr_guzel"
    country="TR"
    catalog_id="guzel-ada-gida-tr-kampanyalar"
    retailer=RETAILER
    max_items=len(REVIEWED)

    def parse(self,listing,detail,sku,observed):
        path,title,variant,size,filename=REVIEWED[sku]
        image=BASE+"/cdn/shop/files/"+filename
        url=BASE+"/products/"+path
        sections=re.findall(r'<h2[^>]*>Güzel Kampanyalar</h2>(.*?)</carousel-slider>',listing,re.S)
        if len(sections)!=1:
            raise ValueError("Güzel campaign section missing or ambiguous")
        cards=[c for c in re.findall(r'<product-card\b[^>]*>.*?</product-card>',sections[0],re.S)
               if f'href="/products/{path}"' in c]
        if not cards:
            return None
        if len(cards)!=1:
            raise ValueError("Güzel ambiguous card")
        card=unescape(cards[0])
        if title not in card or urlsplit(image).path not in card or set(re.findall(r'data-variant-id="([^"]+)"',card))!={variant}:
            raise ValueError("Güzel listing identity changed")
        if 'price__was' not in card:
            return None
        if "İndirim" not in card or 'data-add-to-cart-text="+ Sepete Ekle"' not in card:
            raise ValueError("Güzel campaign or availability uncertain")
        old,new=_price(card,"s","was"),_price(card,"span","current")
        docs=[json.loads(s) for s in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',detail,re.S)]
        products=[d for d in docs if isinstance(d,dict) and d.get("@type")=="Product" and "offers" in d]
        if len(products)!=1:
            raise ValueError("Güzel product identity missing")
        d=products[0]; o=d["offers"]
        if (d.get("sku")!=sku or d.get("name")!=title or d.get("brand",{}).get("name")!=RETAILER
                or d.get("image")!=image or o.get("@type")!="Offer" or o.get("url")!=url+"?variant="+variant
                or o.get("priceCurrency")!="TRY"):
            raise ValueError("Güzel product, image, variant or currency changed")
        if o.get("availability")!="http://schema.org/InStock":
            return None
        main=re.findall(r'<div class="product-info__price"[^>]*>\s*<div class="price [^"]*">\s*<div class="price__default">(.*?)</div>',detail,re.S)
        if not main or any(old!=_price(m,"s","was") or new!=_price(m,"span","current") for m in main) or Decimal(str(o.get("price")))!=new:
            raise ValueError("Güzel detail and campaign price mismatch")
        if not old>new>0 or (old-new)*100<old*5:
            return None
        return CrawledOffer(id="obs24-guzel-tr-"+sku,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,product_name=title+" (online; check shipping)",normal_price=f"{old:.2f}",promo_price=f"{new:.2f}",currency="TRY",image_url=image,source_url=url,observed_at=observed,locations=[LOCATION.copy()],brand=RETAILER,package_size=size)

    def fetch(self,root,today):
        rows=[r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=[LOCATION]:
            raise ValueError("Güzel catalog scope changed")
        shipping=" ".join(unescape(re.sub(r"<[^>]*>"," ",_page(BASE+"/policies/shipping-policy"))).split())
        if "Türkiye'nin her yerine Yurtiçi Kargo" not in shipping:
            raise ValueError("Güzel national shipping uncertain")
        listing=_page(LISTING); result=[]
        for sku,entry in REVIEWED.items():
            sleep(1.1)
            item=self.parse(listing,_page(BASE+"/products/"+entry[0]),sku,utc_now_iso())
            if item:
                sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Güzel image unavailable")
                result.append(item)
        return result
