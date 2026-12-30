"""Refresh three reviewed Mahler & Co. Swiss own-brand monthly offers."""
import json
import re
from decimal import Decimal
from html import unescape
from urllib.request import Request, urlopen
from time import sleep
from ..models import CrawledOffer, USER_AGENT, utc_now_iso

BASE = "https://mahlerundco.ch"
LISTING = BASE + "/de/799-monatsaktionen"
LOCATION = {"type":"country","country_code":"CH","country":"Switzerland"}
REVIEWED = {
    "6769": ("vorratspackungen/6769-choc-oho-schoggi-mix-7640157673899.html","Choc-Oho! Schoggi-Mix","MM_3026","7640157673899","1kg","12766-home_default/choc-oho-schoggi-mix.jpg"),
    "6137": ("trockenfruechte/6137-schweizer-cassisbeeren--7640157673028.html","Schweizer Cassisbeeren","MM_0387","7640157673028","100g","10549-home_default/schweizer-cassisbeeren-.jpg"),
    "6809": ("apero-snacks/6809-mucki-mix-proteinmischung-mit-soja-500g-7640157673912.html","Mucki-Mix Maxi Proteinmischung mit Soja","MM_3028","7640157673912","500g","13186-home_default/mucki-mix-proteinmischung-mit-soja-500g.jpg"),
}

def _page(url):
    with urlopen(Request(url,headers={"User-Agent":USER_AGENT}),timeout=15) as r:
        data=r.read(1_000_001)
        if r.status!=200 or r.geturl()!=url or len(data)>1_000_000:
            raise ValueError("Mahler response or URL changed")
    return data.decode("utf-8")

def _image_live(url):
    with urlopen(Request(url,headers={"User-Agent":USER_AGENT,"Accept":"image/*"}),timeout=10) as r:
        return r.status==200 and r.geturl()==url and r.headers.get_content_type()=="image/jpeg" and r.read(3)==b"\xff\xd8\xff"

def _text(s):
    return " ".join(unescape(re.sub(r"<[^>]*>"," ",s)).split())

def _price(s,cls):
    values=re.findall(r'<span class="'+re.escape(cls)+r'">\s*(?:statt\s+)?CHF\s*([0-9]+\.[0-9]{2})\s*</span>',s)
    if len(values)!=1:
        raise ValueError("Mahler exact displayed price missing")
    return Decimal(values[0])

class ChMahlerAdapter:
    name="ch_mahler"
    country="CH"
    catalog_id="mahler-ch-monatsaktionen"
    retailer="Mahler & Co."
    max_items=len(REVIEWED)

    def parse(self,listing,detail,pid,observed):
        path,title,sku,gtin,weight,filename=REVIEWED[pid]
        url=BASE+"/de/"+path
        image=BASE+"/"+filename
        cards=re.findall(r'<article[^>]*data-id-product="'+pid+r'"\s+data-id-product-attribute="0"[^>]*>(.*?)</article>',listing,re.S)
        if not cards:
            return None
        if len(cards)!=1 or title not in _text(cards[0]) or url not in cards[0] or image not in cards[0] or weight not in _text(cards[0]):
            raise ValueError("Mahler listing identity or package changed")
        if "price-old" not in cards[0]:
            return None
        new,old=_price(cards[0],"price"),_price(cards[0],"price-old")
        docs=[json.loads(x) for x in re.findall(r'<script[^>]*type=[\x22\x27]application/ld\+json[\x22\x27][^>]*>(.*?)</script>',detail,re.S)]
        matches=[d for d in docs if isinstance(d,dict) and d.get("@type")=="Product"]
        if len(matches)!=1:
            raise ValueError("Mahler product identity missing")
        p=matches[0]; o=p["offers"]
        if (p.get("name")!=title or p.get("sku")!=sku or p.get("gtin13")!=gtin or p.get("image")!=image
                or p.get("brand",{}).get("name")!="Mahler Eigenmarke" or o.get("@type")!="Offer" or o.get("url")!=url
                or o.get("priceCurrency")!="CHF" or o.get("sku")!=sku or o.get("gtin13")!=gtin
                or unescape(o.get("seller",{}).get("name",""))!="Mahler & Co."):
            raise ValueError("Mahler product, brand, currency or image changed")
        if o.get("availability")!="http://schema.org/InStock":
            return None
        plain=_text(detail)
        if f"Artikel: {sku} / an Lager" not in plain or f"Beutel/{weight} In den Warenkorb" not in plain:
            raise ValueError("Mahler stock or package uncertain")
        if (new!=_price(detail,"current-price-display price current-price-discount") or old!=_price(detail,"regular-price")
                or Decimal(str(o.get("price")))!=new):
            raise ValueError("Mahler detail and listing price mismatch")
        if not old>new>0 or (old-new)*100<old*5:
            return None
        return CrawledOffer(id="obs24-mahler-ch-"+pid,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
                            product_name=title+" (online; check delivery date and shipping)",normal_price=f"{old:.2f}",promo_price=f"{new:.2f}",
                            currency="CHF",image_url=image,source_url=url,observed_at=observed,locations=[LOCATION.copy()],
                            brand="Mahler Eigenmarke",package_size=weight,barcode=gtin)

    def fetch(self,root,today):
        rows=[r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=[LOCATION]:
            raise ValueError("Mahler catalog scope changed")
        ship=_text(_page(BASE+"/infos/okologischer-versand"))
        if "schweizweit" not in ship or "CHF 9.90" not in ship or "CHF 50.00" not in ship:
            raise ValueError("Mahler delivery scope changed")
        listing=_page(LISTING)
        result=[]
        for pid,entry in REVIEWED.items():
            sleep(1.1)
            item=self.parse(listing,_page(BASE+"/de/"+entry[0]),pid,utc_now_iso())
            if item:
                sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Mahler image unavailable")
                result.append(item)
        return result
