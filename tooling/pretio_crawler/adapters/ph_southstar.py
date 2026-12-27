"""Revalidate two reviewed Southstar online payday cosmetics only."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from ..models import CrawledOffer, http_get_json, http_get_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://southstardrug.com.ph"
LISTING = BASE + "/collections/end-of-month-payday-sale"
LOCATION = {"type": "country", "country_code": "PH", "country": "Philippines"}
# Exact reviewed Shopify product, single variant, SKU, title, and individual image.
REVIEWED = {
    "96064": (8088999428143, 44615830405167, "sola-foundation-primer-natural-beige-7ml-sachet",
              "SOLA Foundation Primer Natural Beige 7ml Sachet", "1768295550"),
    "96066": (8088999493679, 44615830503471, "sola-liquid-cushion-foundation-sand-beige-7ml-sachet",
              "SOLA Cushion Ultra Matte Sand Beige 7ml Sachet", "1768295408"),
}

class _Meta(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.values = {}
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and a.get("property") in ("og:price:amount", "og:price:currency", "og:image:secure_url"):
            if a["property"] in self.values:
                raise ValueError("Southstar duplicate product metadata")
            self.values[a["property"]] = a.get("content")


def _money(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", raw):
        raise ValueError("Southstar malformed monetary value")
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("Southstar malformed monetary value") from exc


class PhSouthstarAdapter:
    name = "ph_southstar"
    country = "PH"
    catalog_id = "southstar-drug-ph-payday-sale"
    retailer = "Southstar Drug"
    max_items = len(REVIEWED)

    def parse(self, collection, page, sku, observed):
        pid, vid, slug, title, ver = REVIEWED[sku]
        rows = collection.get("products")
        if not isinstance(rows, list) or not rows or len(rows) >= 50 or not all(isinstance(x, dict) for x in rows):
            raise ValueError("Southstar collection incomplete or changed")
        matches = [p for p in rows if p.get("id") == pid or p.get("handle") == slug]
        if len(matches) != 1:
            raise ValueError("Southstar reviewed collection membership uncertain")
        product = matches[0]
        if (product.get("id") != pid or product.get("handle") != slug or product.get("title") != title
                or len(product.get("variants", [])) != 1):
            raise ValueError("Southstar product/variant identity changed")
        variant = product["variants"][0]
        if (variant.get("id") != vid or variant.get("product_id") != pid or variant.get("sku") != sku
                or variant.get("title") != "Default Title" or variant.get("requires_shipping") is not True):
            raise ValueError("Southstar reviewed variant changed")
        url = BASE + "/products/" + slug
        image = BASE + "/cdn/shop/files/" + sku + ".jpg?v=" + ver
        cdn = "https://cdn.shopify.com/s/files/1/0257/1884/9583/files/" + sku + ".jpg?v=" + ver
        images = product.get("images", [])
        if not any(x.get("src") == cdn and x.get("product_id") == pid for x in images):
            raise ValueError("Southstar reviewed image changed")
        starts = list(re.finditer(r'\{"id":' + str(pid) + r',"title":', page))
        if len(starts) != 1:
            raise ValueError("Southstar product detail data missing or ambiguous")
        detail = json.JSONDecoder().raw_decode(page[starts[0].start():])[0]
        if (detail.get("id") != pid or detail.get("handle") != slug or detail.get("title") != title
                or detail.get("requires_selling_plan") is not False or detail.get("selling_plan_groups") != []
                or detail.get("price_varies") is not False or detail.get("compare_at_price_varies") is not False
                or detail.get("featured_image") != image.removeprefix("https:")
                or detail.get("images") != [image.removeprefix("https:")]
                or len(detail.get("variants", [])) != 1):
            raise ValueError("Southstar detail identity or purchase terms changed")
        dv = detail["variants"][0]
        if (dv.get("id") != vid or dv.get("sku") != sku or dv.get("title") != "Default Title"
                or dv.get("requires_selling_plan") is not False or dv.get("selling_plan_allocations") != []
                or dv.get("requires_shipping") is not True
                or dv.get("quantity_rule") != {"min": 1, "max": None, "increment": 1}):
            raise ValueError("Southstar detail variant or purchase terms changed")
        if variant.get("available") is False and dv.get("available") is False and detail.get("available") is False:
            return None
        if not all(x is True for x in (variant.get("available"), dv.get("available"), detail.get("available"))):
            raise ValueError("Southstar stock inconsistent")
        current = _money(variant.get("price"))
        meta = _Meta(page).values
        if (current <= 0 or detail.get("price") != int(current * 100) or dv.get("price") != int(current * 100)
                or meta.get("og:price:currency") != "PHP" or _money(meta.get("og:price:amount")) != current
                or meta.get("og:image:secure_url") != image):
            raise ValueError("Southstar detail price, currency or image inconsistent")
        raw = variant.get("compare_at_price")
        if raw is None and detail.get("compare_at_price") in (None, 0) and dv.get("compare_at_price") in (None, 0):
            return None
        regular = _money(raw)
        if detail.get("compare_at_price") != int(regular * 100) or dv.get("compare_at_price") != int(regular * 100):
            raise ValueError("Southstar regular price inconsistent")
        if regular <= current or (regular - current) * 100 < regular * 5:
            return None
        sections = [body for attrs, body in re.findall(r'<product-info\b([^>]*)>(.*?)</product-info>', page, re.S)
                    if f'data-url="/products/{slug}"' in attrs]
        if len(sections) != 1:
            raise ValueError("Southstar exact product display missing")
        previous = re.findall(r'<small class="price-item price-item--regular">\s*₱([0-9.]+)\s*</small>', sections[0])
        if len(previous) != 1 or _money(previous[0]) != regular:
            raise ValueError("Southstar actual retailer regular price not displayed")
        return CrawledOffer(id="obs24-southstar-ph-" + sku, catalog_id=self.catalog_id,
                            retailer=self.retailer, country=self.country, product_name=title + " (online, check stock)",
                            normal_price=f"{regular:.2f}", promo_price=f"{current:.2f}", currency="PHP",
                            source_url=url, image_url=image, observed_at=observed, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("Southstar catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PH.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in {"obs24-southstar-ph-" + sku for sku in REVIEWED}
                    or row["locations"] != [LOCATION]):
                raise ValueError("Southstar unreviewed prior item")
        collection = http_get_json(LISTING + "/products.json?limit=50")
        observed = utc_now_iso()

        def fetch_one(sku):
            item = self.parse(collection, http_get_text(BASE + "/products/" + REVIEWED[sku][2]), sku, observed)
            if item and not _image_live(item.image_url):
                raise ValueError("Southstar reviewed image unavailable")
            return item

        with ThreadPoolExecutor(max_workers=2) as pool:
            return [x for x in pool.map(fetch_one, REVIEWED) if x]
