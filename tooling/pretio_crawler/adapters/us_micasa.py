"""Refresh the reviewed Mi Casa Market Washington pickup promotion."""
import json
import re
from decimal import Decimal
from html import unescape
from urllib.request import Request, urlopen
from ..models import CrawledOffer, USER_AGENT, utc_now_iso

BASE = "https://www.micasamarketusa.com"
LISTING = BASE + "/weekly-specials"
URL = BASE + "/product-page/watermelon-sandia"
IMAGE = "https://static.wixstatic.com/media/682241_79651edf8b284fd18970b3e4ab2c9d26~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg"
TITLE = "Watermelon | Sandia"
DESCRIPTION = "Item is sold in eaches and priced by the pound. Please note below the approximate weight of each. Approx. 5.4 lb per each"
APP_ID = "1380b703-ce81-ff05-f115-39571d94dfcd"
LOCATIONS = [{"type":"city","country_code":"US","country":"United States","province_code":"US-WA","province":"Washington","city_code":"geonames:"+code,"city":city}
             for code,city in [("5803990","Moses Lake"),("5805879","Othello"),("5793832","Ephrata")]]
ADDRESSES = ("723 W 3rd Ave, Moses Lake, WA. 98837", "535 S 1st Ave, Othello, WA. 99344", "444 E Division Ave, Ephrata WA. 98823")

def _page(url):
    with urlopen(Request(url, headers={"User-Agent":USER_AGENT}), timeout=15) as response:
        data = response.read(3_000_001)
        if response.status != 200 or response.geturl() != url or len(data)>3_000_000:
            raise ValueError("Mi Casa response or URL changed")
    return data.decode("utf-8")

def _image_live():
    with urlopen(Request(IMAGE, headers={"User-Agent":USER_AGENT,"Accept":"image/*"}), timeout=12) as response:
        return response.status == 200 and response.geturl() == IMAGE and response.headers.get_content_type() == "image/jpeg" and response.read(3) == b"\xff\xd8\xff"

def _text(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split())

class UsMiCasaAdapter:
    name = "us_micasa"
    country = "US"
    catalog_id = "mi-casa-market-us-weekly"
    retailer = "Mi Casa Market"
    max_items = 1

    def parse(self, listing, detail, observed):
        cards = [_text(c) for c in re.findall(r'<a[^>]*href="'+re.escape(URL)+r'"[^>]*>(.*?)</a>', listing, re.S)]
        cards = [c for c in cards if "Regular Price" in c and "Sale Price" in c]
        if not cards:
            return None
        if len(cards) != 1:
            raise ValueError("Mi Casa ambiguous listing")
        warm = re.findall(r'<script type="application/json" id="wix-warmup-data">(.*?)</script>', detail, re.S)
        if len(warm) != 1:
            raise ValueError("Mi Casa product state unavailable")
        p = json.loads(warm[0])["appsWarmupData"][APP_ID]["productPage_USD_watermelon-sandia"]["catalog"]["product"]
        if (p.get("id") != "c5e31e15-a2c5-0da3-1eec-8a0550ccceb7" or p.get("name") != TITLE or p.get("sku") != "4032"
                or p.get("urlPart") != "watermelon-sandia" or p.get("currency") != "USD" or p.get("isVisible") is not True
                or p.get("productType") != "physical" or p.get("options") != [] or p.get("customTextFields") != []
                or p.get("fileFields") != [] or p.get("subscriptionPlans") != {"list":[],"oneTimePurchase":None}):
            raise ValueError("Mi Casa product identity or terms changed")
        variants=p.get("productItems")
        if not isinstance(variants,list) or len(variants)!=1:
            raise ValueError("Mi Casa variant changed")
        v=variants[0]
        if (v.get("id")!="cf72c94e-50f9-4db0-8fb0-8bc380c2aacd" or v.get("sku")!="4032"
                or v.get("isVisible") is not True or v.get("optionsSelections")!=[]
                or v.get("availableForPreOrder") is not False or v.get("subscriptionPlans") not in ({},{"list":[]})
                or v.get("automaticDiscount") is not None or v.get("surcharge")!=0):
            raise ValueError("Mi Casa variant requirements changed")
        docs=[json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S)]
        matches=[d for d in docs if isinstance(d,dict) and d.get("@type")=="Product" and d.get("name")==TITLE]
        if len(matches)!=1:
            raise ValueError("Mi Casa identity evidence missing")
        d=matches[0]; o=d["offers"]
        if (d.get("sku")!="4032" or d.get("description")!=DESCRIPTION or o.get("@type")!="Offer"
                or o.get("url")!=URL or o.get("priceCurrency")!="USD"
                or o.get("seller")!={"@type":"Organization","name":"Mi Casa Market","sameAs":BASE}
                or IMAGE not in [m.get("contentUrl") for m in d.get("image",[])]
                or IMAGE not in [m.get("fullUrl") for m in p.get("media",[])]):
            raise ValueError("Mi Casa unit, source, currency or image changed")
        if (p.get("isInStock") is not True or p.get("inventory",{}).get("status")!="in_stock"
                or v.get("inventory",{}).get("status")!="in_stock" or o.get("availability")!="https://schema.org/InStock"):
            return None
        n,q=p.get("price"),p.get("discountedPrice")
        if (type(n) not in (int,float) or type(q) not in (int,float) or not n>0 or not q>0
                or p.get("comparePrice")!=q or v.get("price")!=n or v.get("comparePrice")!=q
                or Decimal(str(o.get("price")))!=Decimal(str(q))):
            raise ValueError("Mi Casa price inconsistent")
        if q>=n or (Decimal(str(n))-Decimal(str(q)))*100<5*Decimal(str(n)):
            return None
        if cards[0] != f"{TITLE} Regular Price ${n:.2f} Sale Price ${q:.2f}" or v.get("hasDiscount") is not True:
            raise ValueError("Mi Casa actual checkout and advertised discount disagree")
        return CrawledOffer(id="obs24-micasa-us-4032",catalog_id=self.catalog_id,retailer=self.retailer,
                            country=self.country,product_name="Watermelon (per lb; approx. 5.4 lb each, check store pickup)",
                            normal_price=f"{n:.2f}",promo_price=f"{q:.2f}",currency="USD",image_url=IMAGE,
                            source_url=URL,observed_at=observed,locations=[x.copy() for x in LOCATIONS],package_size="per lb")

    def fetch(self, root, today):
        rows=[r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=LOCATIONS:
            raise ValueError("Mi Casa catalog scope changed")
        loc=_text(_page(BASE+"/location"))
        if any(a not in loc for a in ADDRESSES) or "Order Online Pickup" not in loc:
            raise ValueError("Mi Casa pickup locations changed")
        row=self.parse(_page(LISTING),_page(URL),utc_now_iso())
        if row and not _image_live():
            raise ValueError("Mi Casa exact product image unavailable")
        return [row] if row else []
