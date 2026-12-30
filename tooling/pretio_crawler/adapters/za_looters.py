"""Bounded, reviewed Looters online clearance offers; no claimed end date."""
import json
import re
from decimal import Decimal
from time import sleep
from urllib.request import Request, urlopen

from ..models import CrawledOffer, utc_now_iso, USER_AGENT
from .cl_super10 import _image_live

BASE = "https://looters.co.za"
LISTING = BASE + "/shop/swoof/product_cat-promotions/"
LOCATION = {"type": "country", "country_code": "ZA", "country": "South Africa"}
REVIEWED = {
    "koo-mixed-vegetables-in-brine": ("6001024103184", "Koo Mixed Vegetables In Brine", "410 g", "2026/06/Koo-Mixed-Vegetables-In-Brine.webp"),
    "dilmah-premium-ceylon-tea": ("9312631106428", "Dilmah Premium Ceylon Tea", "200 g", "2026/11/Dilmah-Premium-Ceylon-Tea.webp"),
}


def _page(url):
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=15) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Looters unexpected URL")
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("Looters oversized response")
    return raw.decode("utf-8")


def _pair(text):
    amounts = []
    for tag in ("del", "ins"):
        match = re.findall(r"<"+tag+r'><span class="woocommerce-Price-amount amount"><bdi><span class="woocommerce-Price-currencySymbol"[^>]*>&#82;</span>([0-9]+\.[0-9]{2})</bdi></span></'+tag+">", text)
        if len(match) != 1:
            raise ValueError("Looters explicit price pair missing")
        amounts.append(Decimal(match[0]))
    return tuple(amounts)


class ZaLootersAdapter:
    name = "za_looters"
    country = "ZA"
    catalog_id = "looters-za-promotions"
    retailer = "Looters Warehouse"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, slug, observed):
        sku, title, size, image_path = REVIEWED[slug]
        url = BASE + "/products/" + slug + "/"
        image = BASE + "/wp-content/uploads/" + image_path
        cards = [s for s in re.findall(r'<a href="'+re.escape(url)+r'" class="woocommerce-LoopProduct-link woocommerce-loop-product__link">(.*?)</a>', listing, re.S)]
        if not cards:
            return None
        if len(cards) != 1 or title not in cards[0] or 'Sale!' not in cards[0]:
            raise ValueError("Looters listing identity changed")
        normal, promo = _pair(cards[0])
        docs = [json.loads(s) for s in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', detail, re.S)]
        products = [r for d in docs if isinstance(d, dict) for r in d.get("@graph", []) if r.get("@type") == "Product"]
        if len(products) != 1:
            raise ValueError("Looters product identity missing")
        p = products[0]
        if (p.get("sku") != sku or p.get("name") != title+" - Looters Warehouse"
                or p.get("@id") != url+"#richSnippet" or [x.get("url") for x in p.get("image", [])] != [image]):
            raise ValueError("Looters reviewed product changed")
        o = p.get("offers", {})
        if (o.get("@type") != "Offer" or o.get("url") != url or o.get("priceCurrency") != "ZAR"
                or o.get("seller", {}).get("name") != "Looters" or o.get("seller", {}).get("url") != BASE):
            raise ValueError("Looters offer identity changed")
        if o.get("availability") != "http://schema.org/InStock":
            return None
        regions = set()
        for shipping in o.get("shippingDetails", []):
            dest = shipping.get("shippingDestination", {})
            if dest.get("addressCountry") != "ZA":
                raise ValueError("Looters shipping country changed")
            regions.update(dest.get("addressRegion", []))
        if regions != {"WC", "EC", "FS", "GP", "KZN", "LP", "MP", "NC", "NW"}:
            raise ValueError("Looters delivery scope changed")
        prices = re.findall(r'<p class="price">(.*?)</p>', detail, re.S)
        if len(prices) != 1 or _pair(prices[0]) != (normal, promo) or Decimal(o["price"]) != promo:
            raise ValueError("Looters price disagreement")
        if not normal > promo > 0 or (normal-promo)*100 < normal*5:
            return None
        return CrawledOffer(id="obs24-looters-"+sku, catalog_id=self.catalog_id, retailer=self.retailer,
            country="ZA", product_name=title+" "+size+" (clearance; check best-before date, delivery extra)",
            package_size=size, normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="ZAR",
            source_url=url, image_url=image, observed_at=observed, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        rows = [r for r in json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != [LOCATION]:
            raise ValueError("Looters catalog changed")
        listing = _page(LISTING)
        results = []
        for slug in REVIEWED:
            sleep(1.1)
            item = self.parse(listing, _page(BASE+"/products/"+slug+"/"), slug, utc_now_iso())
            if item:
                sleep(1.1)
                if not _image_live(item.image_url):
                    raise ValueError("Looters product image unavailable")
                results.append(item)
        return results
