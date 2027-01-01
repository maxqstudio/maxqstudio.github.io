"""Revalidate individually reviewed Iloilo online promo-price pairs."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.error import HTTPError

from ..models import CrawledOffer, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://store.iloilosupermart.com"
LISTING = BASE + "/product-category/great-deals/"
LOCATION = {'type': 'city',
 'country_code': 'PH',
 'country': 'Philippines',
 'province_code': 'geonames:7521304',
 'province': 'Western Visayas',
 'city_code': 'geonames:1711005',
 'city': 'Iloilo'}
REVIEWED = {'obs24-iloilo-ph-388086': ('388086',
                            '88009',
                            'Basin Green/Yellow-Big Save 115',
                            'https://store.iloilosupermart.com/product/basin-green-yellow-big/',
                            'https://store.iloilosupermart.com/wp-content/uploads/2026/08/Artboard-1Squares-2-1.jpg',
                            'Basin Green/Yellow Big (Iloilo online, stock limited)',
                            '180.00',
                            '65.00'),
 'obs24-iloilo-ph-258690': ('258690',
                            '88013',
                            'Ceramic Cruet 250ml Less 50%',
                            'https://store.iloilosupermart.com/product/ceramic-cruet-250ml/',
                            'https://store.iloilosupermart.com/wp-content/uploads/2026/08/Artboard-3Squares.jpg',
                            'Ceramic Cruet 250 ml (Iloilo online, stock limited)',
                            '419.50',
                            '209.75'),
 'obs24-iloilo-ph-262296': ('262296',
                            '88011',
                            'Storage Box Less 50%',
                            'https://store.iloilosupermart.com/product/storage-box/',
                            'https://store.iloilosupermart.com/wp-content/uploads/2026/08/Artboard-5Squares.jpg',
                            'Storage Box (Iloilo online, stock limited)',
                            '300.00',
                            '150.00'),
 'obs24-iloilo-ph-339989': ('339989', '88015', 'Baby Bed Less 50%',
                            BASE + '/product/baby-bed/',
                            BASE + '/wp-content/uploads/2026/08/Artboard-7Squares.jpg',
                            'Baby Bed (Iloilo online, stock limited)', '6790.00', '3395.00'),
 'obs24-iloilo-ph-340093': ('340093', '88010', 'Basin Green/Yellow-Small Less 50%',
                            BASE + '/product/basin-green-yellow-small/',
                            BASE + '/wp-content/uploads/2026/08/Artboard-2Squares-1.jpg',
                            'Basin Green/Yellow Small (Iloilo online, stock limited)', '70.00', '35.00'),
 'obs24-iloilo-ph-260655': ('260655', '88012', 'Oversleeve Less 50%',
                            BASE + '/product/oversleeve/',
                            BASE + '/wp-content/uploads/2026/08/Artboard-4Squares.jpg',
                            'Oversleeve (Iloilo online, stock limited)', '50.30', '25.15'),
 'obs24-iloilo-ph-331610': ('331610', '86646', '3PC FITTED T200 PL FORBES GRAY KING LESS 20%',
                            BASE + '/product/3pc-fitted-t200-pl-forbes-gray-king-less-20/',
                            BASE + '/wp-content/uploads/2026/06/SQUARES-11.jpg',
                            '3pc Fitted T200 PL Forbes Gray King (Iloilo online, stock limited)', '2200.00', '1760.00')}

class PhIloiloAdapter:
    name = "ph_iloilo"
    country = "PH"
    catalog_id = "iloilo-supermart-ph-great-deals"
    retailer = "Iloilo Supermart"
    max_items = len(REVIEWED)

    def parse(self, page, ident, observed):
        sku,pid,title,url,image,name,normal,promo = REVIEWED[ident]
        # Exact retailer title explicitly states the savings; only the already-reviewed
        # price pair is accepted. A changed title or price requires manual review.
        headings = re.findall(r'<h1 class="product_title entry-title">(.*?)</h1>', page, re.S)
        if headings != [title]:
            raise ValueError("Iloilo reviewed discount title changed")
        docs = [json.loads(x) for x in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',page,re.S)]
        products = [x for x in docs if isinstance(x,dict) and x.get("@type")=="Product"]
        if len(products) != 1:
            raise ValueError("Iloilo product data missing")
        p=products[0]
        if p.get("sku")!=sku or p.get("name")!=title or p.get("image")!=image or p.get("url")!=url:
            raise ValueError("Iloilo reviewed identity/image changed")
        offers=p.get("offers")
        if not isinstance(offers,list) or len(offers)!=1:
            raise ValueError("Iloilo exact offer missing")
        o=offers[0]
        if (o.get("url")!=url or o.get("@type")!="Offer" or o.get("priceCurrency")!="PHP"
                or o.get("seller",{}).get("url")!=BASE
                or o.get("seller",{}).get("name")!="Iloilo Supermart Online- Aton Guid ini!"
                or o.get("priceSpecification",{}).get("priceCurrency")!="PHP"):
            raise ValueError("Iloilo offer identity/currency changed")
        if o.get("availability")=="http://schema.org/OutOfStock" and '<p class="stock out-of-stock">' in page:
            return None
        stock=re.findall(r'<p class="stock in-stock">([1-9][0-9]*) in stock</p>',page)
        if o.get("availability")!="http://schema.org/InStock" or len(stock)!=1:
            raise ValueError("Iloilo stock uncertain")
        price=re.findall(r'<p class="price"><span class="woocommerce-Price-amount amount"><bdi><span class="woocommerce-Price-currencySymbol">&#8369;</span>((?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\.[0-9]{2})</bdi></span></p>',page)
        if (len(price)!=1 or Decimal(price[0].replace(",",""))!=Decimal(promo)
                or Decimal(str(o.get("price")))!=Decimal(promo)
                or Decimal(str(o.get("priceSpecification",{}).get("price")))!=Decimal(promo)):
            raise ValueError("Iloilo reviewed promotion price changed")
        forms=re.findall(r'<form class="cart" action="([^"]+)"[^>]*>(.*?)</form>',page,re.S)
        if len(forms)!=1 or forms[0][0]!=url or f'name="add-to-cart" value="{pid}"' not in forms[0][1]:
            raise ValueError("Iloilo purchase terms changed")
        form = forms[0][1]
        qty = re.findall(r'<input\b[^>]*\bname="quantity"[^>]*>', form)
        if len(qty) != 1:
            raise ValueError("Iloilo quantity uncertain")
        regular_qty = re.search(r'\bmin="1"\s+max="[1-9][0-9]*"\s+name="quantity"\s+value="1"', qty[0])
        single_qty = (stock == ["1"] and re.search(r'\btype="hidden"(?=\s|/?>)', qty[0])
                      and re.search(r'\bname="quantity"\s+value="1"', qty[0]))
        if not (regular_qty or single_qty):
            raise ValueError("Iloilo purchase terms changed")
        return CrawledOffer(id=ident,catalog_id=self.catalog_id,retailer=self.retailer,country=self.country,
                            product_name=name,normal_price=normal,promo_price=promo,currency="PHP",
                            source_url=url,image_url=image,observed_at=observed,locations=[LOCATION.copy()])

    def _reviewed_offer(self, ident, observed, listing):
        url = REVIEWED[ident][3]
        try:
            page = http_get_text(url)
        except HTTPError as exc:
            # Only a confirmed disappearance from the live Great Deals listing
            # plus a missing product page is safe to treat as unavailable.
            if (exc.code in (404, 410) and url not in listing
                    and any(row[3] in listing for key, row in REVIEWED.items() if key != ident)):
                return None
            raise
        item = self.parse(page, ident, observed)
        if item and not _image_live(item.image_url):
            raise ValueError("Iloilo reviewed image unavailable")
        return item

    def fetch(self,root,today):
        cat=json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows=[r for r in cat["items"] if r["id"]==self.catalog_id]
        if len(rows)!=1 or rows[0]["url"]!=LISTING or rows[0]["locations"]!=[LOCATION]:
            raise ValueError("Iloilo reviewed geography or catalog changed")
        previous=json.loads((root/"pretio/promos/highlights/global/PH.json").read_bytes())
        for row in previous["items"]:
            if row["catalog_id"]==self.catalog_id and (row["id"] not in REVIEWED
                    or row["source_url"]!=REVIEWED[row["id"]][3] or row["locations"]!=[LOCATION]):
                raise ValueError("Iloilo unreviewed prior item")
        listing = http_get_text(LISTING)
        observed=utc_now_iso()
        def get(ident):
            return self._reviewed_offer(ident, observed, listing)
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(get,REVIEWED) if x]
