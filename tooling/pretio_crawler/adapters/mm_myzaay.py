"""MyZAAY fixed-price, single-variant Yangon online promotions."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import urlsplit

from ..models import CrawledOffer, http_get_text, truncate_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://myzaay.com"
LISTING = BASE + "/collections/sameday-delivery"
CITY = {"type": "city", "country_code": "MM", "country": "Myanmar",
        "province_code": "geonames:1298822", "province": "Yangon",
        "city_code": "geonames:1298824", "city": "Yangon"}
HANDLE = re.compile(r"[a-z0-9][a-z0-9-]{0,149}")
IMG = re.compile(r"https://cdn\.shopify\.com/s/files/1/0521/4863/3751/(?:files|products)/[A-Za-z0-9_.-]+\.(?:jpg|jpeg|png|webp)\?v=\d+", re.I)
LEGACY = "milla-sweetened-flavoured-milk-180ml-4pcs"
# Images must be inspected before inclusion. Some Shopify product assets are
# outdated dated campaign banners while product JSON still reports a discount.
APPROVED_IMAGES = {LEGACY: "https://cdn.shopify.com/s/files/1/0521/4863/3751/products/Millamilk180x4pc.jpg?v=1646038503"}


def _url(handle):
    if not isinstance(handle, str) or not HANDLE.fullmatch(handle):
        raise ValueError("MyZAAY invalid product handle")
    return BASE + "/products/" + handle


def _fixed(row):
    if row.get("vendor") != "MyZAAY Supermarket" or not isinstance(row.get("variants"), list) or len(row["variants"]) != 1:
        return False
    v = row["variants"][0]
    return (v.get("title") == "Default Title" and v.get("option1") == "Default Title"
            and not v.get("option2") and not v.get("option3"))


def candidates(data):
    products = data.get("products")
    if not isinstance(products, list) or not products:
        raise ValueError("MyZAAY listing missing")
    result = []
    for p in products:
        if not isinstance(p, dict) or not _fixed(p):
            continue
        v = p["variants"][0]
        try:
            n, q = Decimal(str(v["compare_at_price"])), Decimal(str(v["price"]))
            if v.get("available") is True and n > q > 0 and 100*(n-q) >= 5*n:
                result.append(_url(p.get("handle")))
        except (KeyError, ValueError, ArithmeticError):
            continue
    return list(dict.fromkeys(result))


class MmMyzaayAdapter:
    name = "mm_myzaay"
    country = "MM"
    catalog_id = "myzaay-mm-yangon-grocery"
    retailer = "MyZAAY Supermarket"
    max_items = 12

    def parse(self, data, page, url, observed, prior=None):
        handle = url.removeprefix(BASE+"/products/")
        if _url(handle) != url or data.get("handle") != handle or data.get("url") != "/products/"+handle:
            raise ValueError("MyZAAY product identity mismatch")
        if not _fixed(data) or data.get("price_varies") is not False or data.get("compare_at_price_varies") is not False:
            raise ValueError("MyZAAY variable/missing product")
        v = data["variants"][0]
        vid = v.get("id")
        name = data.get("title")
        if type(vid) is not int or vid <= 0 or not isinstance(name,str) or not name.strip():
            raise ValueError("MyZAAY invalid variant")
        if handle == LEGACY and (vid != 41798077776023 or name != "Milla Sweetened Flavoured Milk 180ml*4pcs"):
            raise ValueError("MyZAAY reviewed SKU or title changed")
        if prior and prior["id"] not in (f"obs24-myzaay-mm-{vid}", "obs24-myzaay-mm-milla-milk-180ml-4pc" if handle == LEGACY and vid == 41798077776023 else ""):
            raise ValueError("MyZAAY prior variant mismatch")
        if v.get("available") is False and data.get("available") is False:
            return None
        if v.get("available") is not True or data.get("available") is not True:
            raise ValueError("MyZAAY stock unknown")
        if (v.get("requires_selling_plan") is not False or data.get("requires_selling_plan") is not False
                or v.get("quantity_price_breaks") != [] or v.get("quantity_rule") != {"min":1,"max":None,"increment":1}):
            raise ValueError("MyZAAY purchase conditions ambiguous")
        # Gift, membership, bundle, and multi-buy offers are not single-unit own-price evidence.
        if re.search(r"\b(?:get|free|gift|member|bundle|buy\s+[2-9])\b", name, re.I):
            return None
        q,n = v.get("price"),v.get("compare_at_price")
        if type(q) is not int or q<=0 or data.get("price")!=q or data.get("compare_at_price")!=n:
            raise ValueError("MyZAAY price mismatch")
        if n is None:
            return None
        if type(n) is not int or q%100 or n%100:
            raise ValueError("MyZAAY invalid minor units")
        if not(n>q and 100*(n-q)>=5*n):
            return None
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',page,re.S)]
        docs = [d for d in docs if isinstance(d,dict) and d.get("@type")=="Product"]
        if len(docs)!=1 or docs[0].get("url")!="/products/"+handle or docs[0].get("brand",{}).get("name")!=self.retailer:
            raise ValueError("MyZAAY product page mismatch")
        offers=docs[0].get("offers")
        if not isinstance(offers,list) or len(offers)!=1:
            raise ValueError("MyZAAY offer not unique")
        offer=offers[0]
        if (offer.get("priceCurrency")!="MMK" or offer.get("url")!=f"/products/{handle}?variant={vid}"
                or offer.get("availability")!="https://schema.org/InStock" or Decimal(str(offer.get("price")))!=Decimal(q)/100):
            raise ValueError("MyZAAY product page price/currency mismatch")
        image=data.get("featured_image")
        if not isinstance(image,str):
            raise ValueError("MyZAAY image missing")
        if image.startswith("//"):
            image="https:"+image
        if not IMG.fullmatch(image) or APPROVED_IMAGES.get(handle) != image:
            raise ValueError("MyZAAY image host/path mismatch")
        if prior:
            old=urlsplit(prior["image_url"])
            new=urlsplit(image)
            if old.scheme=="https" and old.netloc in ("myzaay.com","cdn.shopify.com") and old.path.split("/")[-1]==new.path.split("/")[-1] and old.query==new.query:
                image=prior["image_url"]
        suffix=" (Yangon online, selected delivery areas)"
        name=prior["product_name"] if prior and image==prior["image_url"] else truncate_text(name,120-len(suffix))+suffix
        return CrawledOffer(id=prior["id"] if prior else ("obs24-myzaay-mm-milla-milk-180ml-4pc" if handle == LEGACY else f"obs24-myzaay-mm-{vid}"),catalog_id=self.catalog_id,
            retailer=self.retailer,country=self.country,product_name=name,normal_price=str(n//100),
            promo_price=str(q//100),currency="MMK",image_url=image,source_url=url,observed_at=observed,
            locations=[CITY.copy()],package_size=prior.get("package_size") if prior else None)

    def fetch(self,root,today):
        cat=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows=[r for r in cat["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["locations"]!=[CITY] or rows[0]["url"]!=LISTING:
            raise ValueError("MyZAAY catalog scope changed")
        feed=json.loads((root/"pretio/promos/highlights/global/MM.json").read_bytes())
        prior={}
        for row in feed["items"]:
            if row["catalog_id"]!=self.catalog_id:
                continue
            url=row["source_url"]
            if _url(url.removeprefix(BASE+"/products/"))!=url or row["locations"]!=[CITY]:
                raise ValueError("MyZAAY prior scope mismatch")
            prior[url]=row
        if len(prior)>self.max_items:
            raise ValueError("MyZAAY prior bound exceeded")
        urls=candidates(json.loads(http_get_text(LISTING+"/products.json?limit=50")))
        # Listing is a discovery signal, not evidence of an individual clean image.
        # Always revalidate reviewed products, even if listing order has changed.
        approved = {_url(handle) for handle in APPROVED_IMAGES}
        if not set(prior).issubset(approved):
            raise ValueError("MyZAAY prior product requires image review")
        queue=list(prior)+[x for x in urls if x in approved and x not in prior]
        for url in sorted(approved):
            if url not in queue:
                queue.append(url)
        observed=utc_now_iso()
        def fetch_one(url):
            try:
                item=self.parse(json.loads(http_get_text(url+".js")),http_get_text(url),url,observed,prior.get(url))
                if item and not _image_live(item.image_url):
                    raise ValueError("MyZAAY image unavailable")
                return item
            except (ValueError, OSError, KeyError, TypeError, ArithmeticError):
                if url in prior:
                    raise
                return None
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [item for item in pool.map(fetch_one,queue[:self.max_items]) if item]
