"""Reviewed Bio Špajz national online offers; explicit current prices only."""
import json
import re
from decimal import Decimal
from html import unescape
from time import sleep
from urllib.request import Request, urlopen
from ..models import CrawledOffer, utc_now_iso, USER_AGENT

BASE = "https://www.biospajz.rs"
LISTING = BASE + "/akcijski-proizvodi"
SHIPPING = BASE + "/informacije-o-dostavi"
TERMS = BASE + "/uslovi-koriscenja"
LOCATION = {"type":"country","country_code":"RS","country":"Serbia"}
REVIEWED = {
    "puter-od-bundeve-190g-bio-spajz-2201040": ("2201040","Puter od bundeve 190 g Bio Špajz",190,"2816-1794939658575.jpg"),
    "puter-od-kikirikija-340g-bio-spajz-2201038": ("2201038","Puter od kikirikija 340 g Bio Špajz",340,"2814-1794937151883.jpg"),
    "puter-od-badema-340g-bio-spajz-2201037": ("2201037","Puter od badema 340 g Bio Špajz",340,"2813-1794935138475.jpg"),
    "puter-od-indijskog-oraha-190g-bio-spajz-2201036": ("2201036","Puter od indijskog oraha 190 g Bio Špajz",190,"2812-1794940740330.jpg"),
    "urmin-secer-bio-200g-bio-spajz": ("35030112","Urmin šećer (organski proizvod) 200 g Bio Špajz",200,"urmin-secer-bio-200g-bio-spajz-694ff6f11825d.webp"),
    "ovseni-keks-sa-visnjom-i-kakaom-100-g-bio-spajz": ("2110080","Ovseni keks sa višnjom i kakaom 100 g Bio Špajz",100,"ovseni-keks-sa-visnjom-i-kakaom-100-g-bio-spajz-67de8fc530fb4.webp"),
}


def _page(url):
    with urlopen(Request(url,headers={"User-Agent":USER_AGENT}),timeout=15) as r:
        if r.status != 200 or r.geturl() != url:
            raise ValueError("Bio Spajz URL changed")
        data = r.read(1_000_001)
    if len(data)>1_000_000:
        raise ValueError("Bio Spajz oversized page")
    return data.decode("utf-8")


def _image_live(url):
    with urlopen(Request(url,headers={"User-Agent":USER_AGENT,"Accept":"image/*"}),timeout=12) as r:
        data=r.read(16)
        return r.status==200 and r.geturl()==url and (
            (r.headers.get_content_type()=="image/jpeg" and data.startswith(b"\xff\xd8\xff"))
            or (r.headers.get_content_type()=="image/webp" and data[:4]==b"RIFF" and data[8:12]==b"WEBP"))


def _money(pattern, value):
    matches=re.findall(pattern+r'>([0-9]+(?:\.[0-9]{3})*(?:,[0-9]{1,2})?) RSD</span>',value)
    if len(matches)!=1:
        raise ValueError("Bio Spajz explicit price missing")
    return Decimal(matches[0].replace(".","").replace(",","."))


class RsBiospajzAdapter:
    name="rs_biospajz"
    country="RS"
    catalog_id="bio-spajz-rs-akcije"
    retailer="Bio Špajz"
    max_items=len(REVIEWED)

    def parse(self,listing,detail,slug,observed):
        sku,title,weight,filename=REVIEWED[slug]
        path="/proizvod/"+slug
        url=BASE+path
        image=BASE+"/uploads/store/products/images/"+filename
        cards=re.findall(r'<a[^>]*href="'+re.escape(path)+r'"[^>]*>(.*?)</a>',listing,re.S)
        if not cards:
            return None
        if len(cards)!=1 or title not in unescape(cards[0]) or 'aria-label="Dodaj u korpu"' not in cards[0]:
            raise ValueError("Bio Spajz reviewed listing changed")
        old=_money(r'<span class="price-old"',cards[0])
        new=_money(r'<span class="price-current"',cards[0])
        docs=[json.loads(x) for x in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',detail,re.S)]
        products=[r for d in docs if isinstance(d,dict) for r in d.get("@graph",[]) if r.get("@type")=="Product"]
        if len(products)!=1:
            raise ValueError("Bio Spajz product identity missing")
        p=products[0]
        if (p.get("@id")!=url+"#product" or p.get("url")!=url or p.get("name")!=title or p.get("sku")!=sku
            or p.get("image")!=image or p.get("brand",{}).get("name")!="Bio Špajz"
            or p.get("weight",{}).get("value")!=weight or p.get("weight",{}).get("unitText")!="g"):
            raise ValueError("Bio Spajz product identity changed")
        o=p.get("offers",{})
        if o.get("@type")!="Offer" or o.get("url")!=url or o.get("priceCurrency")!="RSD" or o.get("seller",{}).get("@id")!=BASE+"/#organization":
            raise ValueError("Bio Spajz offer identity changed")
        if o.get("availability")!="https://schema.org/InStock":
            return None
        if not re.search(r'Dostupno \([1-9][0-9]* komada\)',re.sub(r'<!--.*?-->','',detail,flags=re.S)) or "PDV uključen" not in detail:
            raise ValueError("Bio Spajz stock or VAT uncertain")
        if (_money(r'<span class="text-lg text-gray-500 line-through"',detail)!=old
            or _money(r'<span class="text-3xl font-bold text-\[var\(--color-primary\)\]"',detail)!=new or Decimal(str(o.get("price")))!=new):
            raise ValueError("Bio Spajz displayed price mismatch")
        if not old>new>0 or (old-new)*100<old*5:
            return None
        return CrawledOffer(id="obs24-biospajz-"+sku,catalog_id=self.catalog_id,retailer=self.retailer,
            country=self.country,product_name=title+" (online; minimum order 1,000 RSD, delivery extra)",
            normal_price=f"{old:.2f}",promo_price=f"{new:.2f}",currency="RSD",image_url=image,source_url=url,
            observed_at=observed,locations=[LOCATION.copy()],brand="Bio Špajz",package_size=f"{weight} g")

    def fetch(self,root,today):
        rows=[r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=[LOCATION]:
            raise ValueError("Bio Spajz catalog scope changed")
        shipping=_page(SHIPPING)
        if "teritorija Srbije" not in shipping or "MINIMALNA VREDNOST PORUDŽBINE: 1.000 RSD" not in unescape(re.sub(r"<[^>]*>","",_page(TERMS))):
            raise ValueError("Bio Spajz delivery scope changed")
        listing=_page(LISTING)
        result=[]
        for slug in REVIEWED:
            if not re.search(r'<a[^>]*href="/proizvod/'+re.escape(slug)+r'"',listing):
                continue
            sleep(1.1)
            item=self.parse(listing,_page(BASE+"/proizvod/"+slug),slug,utc_now_iso())
            if item:
                sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Bio Spajz image unavailable")
                result.append(item)
        return result
