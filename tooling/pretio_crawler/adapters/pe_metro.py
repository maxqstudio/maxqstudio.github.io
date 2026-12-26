"""Revalidate previously reviewed Metro Peru online offers for Lima only."""
from __future__ import annotations

import gzip
import io
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import urlsplit, parse_qs

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.metro.pe"
LISTING = BASE + "/catalogos"
LOCATION = {'type': 'city',
 'country_code': 'PE',
 'country': 'Peru',
 'province_code': 'geonames:3936451',
 'province': 'Lima Province',
 'city_code': 'geonames:3936456',
 'city': 'Lima'}
REVIEWED = {'obs24-metro-pe-39182755': ('https://www.metro.pe/paneton-con-chispas-sabor-chocolate-cuisine-co-caja-500g/p',
                             '942372',
                             '2050044241905',
                             'Panetón con Chispas Sabor Chocolate Cuisine & Co '
                             'Caja 500g',
                             'https://metroio.vtexassets.com/arquivos/ids/613493/930925-01-69631.jpg?v=638979609773630000',
                             'Panetón con Chispas Sabor Chocolate Cuisine & Co '
                             'Caja 500g (online, Lima; max. 1 ud.)'),
 'obs24-metro-pe-37018': ('https://www.metro.pe/paneton-tradicional-metro-bolsa-800g/p',
                          '37085',
                          '7752748650148',
                          'Panetón Tradicional Metro Bolsa 800g',
                          'https://metroio.vtexassets.com/arquivos/ids/592330/5365-01-18527.jpg?v=638854329783030000',
                          'Panetón Tradicional Metro Bolsa 800g (online, Lima; '
                          'max. 1 ud.)'),
 'obs24-metro-pe-39153575': ('https://www.metro.pe/queso-crema-con-sauco-delice-150g-771276003/p',
                             '555726',
                             '7750618000093',
                             'Queso Crema con Sauco Delice 150g',
                             'https://metroio.vtexassets.com/arquivos/ids/627404/771276003-1-51945.jpg?v=639035877855500000',
                             'Queso Crema con Sauco Delice 150g (online, Lima; '
                             'max. 1 ud.)')}

def _page(url):
    request = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0", "Accept-Encoding":"identity"})
    with urllib.request.urlopen(request, timeout=20) as resp:
        if resp.geturl() != url or resp.status != 200:
            raise ValueError("Metro page identity changed")
        raw = resp.read(2_500_001)
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
            raw = gz.read(2_500_001)
    if len(raw)>2_500_000:
        raise ValueError("Metro page exceeds bound")
    return raw.decode("utf-8")

def _template(page, name):
    values = re.findall(r'<template data-type="json" data-varname="' + name + r'">\s*<script>(.*?)</script>', page, re.S)
    if len(values)!=1:
        raise ValueError("Metro page schema changed")
    return json.loads(values[0])

def _price(value):
    if type(value) not in (int,float):
        raise ValueError("Metro invalid price")
    v=Decimal(str(value))
    if not v.is_finite() or v<=0 or v!=v.quantize(Decimal("0.01")):
        raise ValueError("Metro invalid price")
    return v

class PeMetroAdapter:
    name = "pe_metro"
    country = "PE"
    retailer = "Metro"
    catalog_id = "metro-pe-online-catalogs"
    max_items = len(REVIEWED)

    def parse(self, data, page, ident, observed):
        url,pid,ean,title,image,name = REVIEWED[ident]
        sku=ident.split("-")[-1]
        slug=url.split("/")[-2]
        if not isinstance(data,list) or len(data)!=1:
            raise ValueError("Metro API product not unique")
        p=data[0]
        if p.get("productId")!=pid or p.get("productName")!=title or p.get("link")!=url or len(p.get("items",[]))!=1:
            raise ValueError("Metro API identity changed")
        i=p["items"][0]
        if (i.get("itemId")!=sku or i.get("name")!=title or i.get("ean")!=ean or i.get("measurementUnit")!="un"
                or i.get("unitMultiplier")!=1 or len(i.get("sellers",[]))!=1):
            raise ValueError("Metro SKU or unit changed")
        seller=i["sellers"][0]
        if seller.get("sellerId")!="1" or seller.get("sellerName")!="CENCOSUD RETAIL PERU S.A." or seller.get("sellerDefault") is not True:
            raise ValueError("Metro seller changed")
        offer=seller["commertialOffer"]
        if offer.get("IsAvailable") is not True or type(offer.get("AvailableQuantity")) is not int or offer["AvailableQuantity"]<=0:
            raise ValueError("Metro stock unavailable")
        if any(offer.get(k)!=[] for k in ("Teasers","PromotionTeasers","BuyTogether","DiscountHighLight","GiftSkuIds")):
            raise ValueError("Metro conditional price")
        n,q=_price(offer.get("ListPrice")),_price(offer.get("Price"))
        if _price(offer.get("PriceWithoutDiscount"))!=q:
            raise ValueError("Metro price condition changed")
        link=urlsplit(seller.get("addToCartLink",""))
        params=parse_qs(link.query)
        if (link.scheme,link.netloc,link.path)!=("https","www.metro.pe","/checkout/cart/add") or any(params.get(k)!=[v] for k,v in {"sku":sku,"qty":"1","seller":"1","price":str(int(q*100))}.items()):
            raise ValueError("Metro single-unit evidence changed")
        state=_template(page,"__STATE__")
        runtime=_template(page,"__RUNTIME__")
        culture=runtime.get("culture",{})
        if culture.get("currency")!="PEN" or culture.get("country")!="PER":
            raise ValueError("Metro page currency changed")
        k="Product:"+slug
        main=state[k]
        if main.get("productId")!=pid or main.get("productName")!=title or main.get("linkText")!=slug or len(main.get("items",[]))!=1:
            raise ValueError("Metro page product changed")
        item=state[main["items"][0]["id"]]
        if item.get("itemId")!=sku or item.get("ean")!=ean or item.get("measurementUnit")!="un" or item.get("unitMultiplier")!=1 or len(item.get("sellers",[]))!=1:
            raise ValueError("Metro page SKU changed")
        s=state[item["sellers"][0]["id"]]
        if s.get("sellerId")!="1" or s.get("sellerName")!="CENCOSUD RETAIL PERU S.A." or s.get("sellerDefault") is not True:
            raise ValueError("Metro page seller changed")
        o=state[s["commertialOffer"]["id"]]
        if (o.get("AvailableQuantity")!=offer["AvailableQuantity"] or o.get("teasers")!=[] or o.get("discountHighlights")!=[]
                or _price(o.get("ListPrice"))!=n or _price(o.get("Price"))!=q or _price(o.get("spotPrice"))!=q):
            raise ValueError("Metro page price/stock changed")
        for key,expected in (("listPrice",n),("sellingPrice",q)):
            pri=state["$"+k+".priceRange."+key]
            if _price(pri.get("lowPrice"))!=expected or _price(pri.get("highPrice"))!=expected:
                raise ValueError("Metro price range changed")
        if image not in [state[x["id"]].get("imageUrl") for x in item["images"]] or image.replace("metroio.vtexassets.com","metroio.vteximg.com.br") not in [x.get("imageUrl") for x in i["images"]]:
            raise ValueError("Metro exact reviewed image changed")
        if n<=q or 100*(n-q)<5*n:
            return None
        return CrawledOffer(id=ident,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
            product_name=name,normal_price=f"{n:.2f}",promo_price=f"{q:.2f}",currency="PEN",image_url=image,
            source_url=url,observed_at=observed,locations=[LOCATION.copy()])

    def fetch(self, root, today):
        cat=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows=[r for r in cat["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=[{"type":"country","country_code":"PE","country":"Peru"}]:
            raise ValueError("Metro catalog scope changed")
        feed=json.loads((root/"pretio/promos/highlights/global/PE.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"]==self.catalog_id and (row["id"] not in REVIEWED or row["source_url"]!=REVIEWED[row["id"]][0] or row["locations"]!=[LOCATION]):
                raise ValueError("Metro unreviewed prior item")
        observed=utc_now_iso()
        def fetch_one(ident):
            sku=ident.split("-")[-1]
            url=REVIEWED[ident][0]
            row=self.parse(json.loads(http_get_text(BASE+"/api/catalog_system/pub/products/search?fq=skuId:"+sku)),_page(url),ident,observed)
            if row and not _image_live(row.image_url):
                raise ValueError("Metro image unavailable")
            return row
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [row for row in pool.map(fetch_one,REVIEWED) if row]
