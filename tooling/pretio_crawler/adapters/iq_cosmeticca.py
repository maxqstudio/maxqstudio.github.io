"""Revalidate individually reviewed Cosmeticca Iraq online offers."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://cosmeticca-iraq.com"
LISTING = BASE + "/en/collections/best-sellers"
LOCATION = {"type": "country", "country_code": "IQ", "country": "Iraq"}
# Reviewed exact SKU, variant, title, product image/version and display metadata.
REVIEWED = {
    "flamingo-razor-3-pcs": (
        "obs24-cosmeticca-iq-flamingo-razors", 45295039971459, "326561",
        "FLAMINGO RAZOR 3 PCS", "326561.jpg?v=1755821176",
        "Flamingo Razor 3 pcs (online)", "3 pcs"),
    "nail-clipper-qiang-ren": (
        "obs24-cosmeticca-iq-qiang-ren-nail-clipper", 45295088205955, "326571",
        "NAIL CLIPPER QIANG REN", "326571.jpg?v=1755820560",
        "Qiang Ren Nail Clipper (online; retailer image illustrative)", None),
    "sol-de-janeiro-sprits-shine-4-1-perfume-mist-30-ml-set": (
        "obs24-cosmeticca-iq-sol-spritz", 46620421390467, "333070",
        "SOL DE JANEIRO SPRITS & SHINE 4*1 PERFUME MIST 30 ML SET",
        "SOLDEJANEIROSPRITS_SHINE41PERFUMEMIST30MLSET.png?v=1771831010",
        "Sol de Janeiro Spritz & Shine Perfume Mist Set (online)", "4 × 30 ml"),
}


class IqCosmeticcaAdapter:
    name = "iq_cosmeticca"
    country = "IQ"
    catalog_id = "cosmeticca-iq-offers"
    retailer = "Cosmeticca"
    max_items = len(REVIEWED)

    def parse(self, data, page, handle, observed):
        ident, vid, sku, title, asset, name, size = REVIEWED[handle]
        path = "/en/products/" + handle
        url = BASE + path
        if (data.get("handle") != handle or data.get("url") != path
                or data.get("vendor") != "cosmeticca-iraq" or data.get("title") != title
                or data.get("price_varies") is not False or data.get("compare_at_price_varies") is not False):
            raise ValueError("Cosmeticca product identity changed")
        variants = data.get("variants")
        if not isinstance(variants, list) or len(variants) != 1:
            raise ValueError("Cosmeticca expected single variant")
        v = variants[0]
        if (v.get("id") != vid or v.get("sku") != sku or v.get("title") != "Default Title"
                or v.get("option1") != "Default Title" or v.get("option2") or v.get("option3")):
            raise ValueError("Cosmeticca variant identity changed")
        if data.get("available") is False and v.get("available") is False:
            return None
        if data.get("available") is not True or v.get("available") is not True:
            raise ValueError("Cosmeticca stock unknown")
        if (data.get("requires_selling_plan") is not False or v.get("requires_selling_plan") is not False
                or v.get("quantity_price_breaks") != [] or v.get("quantity_rule") != {"min":1,"max":None,"increment":1}):
            raise ValueError("Cosmeticca purchase requirements changed")
        n,q = v.get("compare_at_price"),v.get("price")
        if type(q) is not int or q<=0 or data.get("price")!=q or data.get("compare_at_price")!=n:
            raise ValueError("Cosmeticca inconsistent price")
        if n is None:
            return None
        if type(n) is not int or n<=0 or n%100 or q%100:
            raise ValueError("Cosmeticca invalid minor units")
        if n<=q or 100*(n-q)<5*n:
            return None
        if data.get("featured_image") != "//cdn.shopify.com/s/files/1/0608/8851/4691/files/"+asset:
            raise ValueError("Cosmeticca reviewed image changed")
        image = BASE+"/cdn/shop/files/"+asset
        # Require the exact Product/AggregateOffer and matching SKU/variant/currency/stock/image.
        docs = [json.loads(s) for s in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',page,re.S)]
        matches = [d for d in docs if isinstance(d,dict) and d.get("@type")=="Product" and d.get("url")==url
                   and isinstance(d.get("offers"),dict) and d["offers"].get("@type")=="AggregateOffer"]
        if len(matches)!=1:
            raise ValueError("Cosmeticca aggregate evidence missing")
        doc=matches[0]
        offers=doc["offers"].get("offers")
        if (doc.get("sku")!=sku or doc.get("name")!=title or doc.get("brand",{}).get("name")!="cosmeticca-iraq"
                or image not in doc.get("image",[]) or not isinstance(offers,list) or len(offers)!=1):
            raise ValueError("Cosmeticca product page identity mismatch")
        o=offers[0]
        if (o.get("sku")!=sku or o.get("url")!=url+f"?variant={vid}" or o.get("image")!=image
                or o.get("priceCurrency")!="IQD" or doc["offers"].get("priceCurrency")!="IQD"
                or o.get("availability")!="https://schema.org/InStock"
                or Decimal(str(o.get("price")))!=Decimal(q)/100):
            raise ValueError("Cosmeticca product price/currency/stock mismatch")
        return CrawledOffer(id=ident,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
                            product_name=name,normal_price=str(n//100),promo_price=str(q//100),currency="IQD",
                            image_url=image+"&width=1946",source_url=url,observed_at=observed,
                            locations=[LOCATION.copy()],package_size=size)

    def fetch(self,root,today):
        catalog=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows=[r for r in catalog["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["locations"]!=[LOCATION] or rows[0]["url"]!=LISTING:
            raise ValueError("Cosmeticca catalog location or URL changed")
        feed=json.loads((root/"pretio/promos/highlights/global/IQ.json").read_bytes())
        known={data[0]: BASE + "/en/products/" + handle for handle,data in REVIEWED.items()}
        for row in feed["items"]:
            if row["catalog_id"]==self.catalog_id and (known.get(row["id"])!=row["source_url"] or row["locations"]!=[LOCATION]):
                raise ValueError("Cosmeticca unreviewed prior item")
        observed=utc_now_iso()
        def fetch_one(handle):
            url=BASE+"/en/products/"+handle
            item=self.parse(json.loads(http_get_text(url+".js")),http_get_text(url),handle,observed)
            if item and not _image_live(item.image_url):
                raise ValueError("Cosmeticca image unavailable")
            return item
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(fetch_one,REVIEWED) if x]
