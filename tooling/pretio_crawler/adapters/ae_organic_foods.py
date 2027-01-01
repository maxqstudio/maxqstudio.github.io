"""Refresh five reviewed Organic Foods & Café Dubai online offers."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from ..models import CrawledOffer, http_get_text, utc_now_iso

BASE = "https://organicfoodsandcafe.com"
LOCATION = {"type": "city", "country_code": "AE", "country": "United Arab Emirates",
            "province_code": "geonames:292224", "province": "Dubai",
            "city_code": "geonames:292223", "city": "Dubai"}

# Existing published identities, exact product UUID, SKU, and image verified on 30 Dec.
REVIEWED = {
    "chiquita-organic-banana-pack": ("598fa392-48fd-11ec-b4fb-0a520340c4c4", "5425003611124", "20261231", "Chiquita Organic Banana Pack", "Chiquita Organic Banana Pack (Dubai online; approx. 1 kg)", "approx. 1 kg", "6a587b88bf8d68.78424900.webp"),
    "organic-avocado-hass-2pcs": ("b8988c71-c6d6-11ec-9db7-0a520340c4c4", "6161103800707", "20261231", "Organic Avocado Hass Pre Pack 2pcs", "Organic Avocado Hass Pre Pack 2 pcs (Dubai online)", "2 pcs", "6b37bbc115c762.06536609.webp"),
    "strawberries-200g1": ("0e9759b1-fa6b-11ef-be46-0af88fd0d23d", "6298044096750", "20270131", "Strawberries 200g", "Pure Harvest Strawberries 200 g (Dubai online; non-organic)", "200 g", "67c973959adcd2.73441478.jpg"),
    "organic-blueberries-125g1": ("c6889637-dfda-11eb-af58-0a8b933a216c", "5600786081061", "20270131", "Organic Blueberries 125g", "Organic Blueberries 125 g (Dubai online)", "125 g", "6b37b6999081f3.24348193.webp"),
    "organic-french-beans-200g": ("d9af4241-da2c-11eb-af58-0a8b933a216c", "6291104286443", "20270131", "Organic Larder French Beans 200g", "Organic Larder French Beans 200 g (Dubai online)", "200 g", "6b37bc010d81c8.31629342.webp"),
}
CDN = "https://organic-public.s3.us-west-1.amazonaws.com/product/"


def _detail(page, uuid, slug):
    chunks = []
    for m in re.finditer(r'self\.__next_f\.push\((\[1,.*?\])\)</script>', page):
        payload = json.loads(m[1])
        if isinstance(payload[1], str):
            chunks.append(payload[1])
    data = "".join(chunks)
    needle = '"id":"' + uuid + '","slug":"' + slug + '"'
    matches = []
    for m in re.finditer(re.escape(needle), data):
        if m.start() and data[m.start()-1] == "{":
            obj, _ = json.JSONDecoder().raw_decode(data[m.start()-1:])
            if "sku" in obj and "discount" in obj:
                matches.append(obj)
    if len(matches) != 1:
        raise ValueError("Organic Foods product identity missing or ambiguous")
    return matches[0]


def _image_live(url):
    with urlopen(Request(url, headers={"Accept": "image/*"}), timeout=8) as response:
        header = response.read(16)
        return response.status == 200 and response.geturl() == url and (
            (url.endswith(".webp") and header[:4] == b"RIFF" and header[8:12] == b"WEBP")
            or (url.endswith(".jpg") and header.startswith(b"\xff\xd8\xff")))


class AeOrganicFoodsAdapter:
    name = "ae_organic_foods"
    country = "AE"
    catalog_id = "organic-foods-cafe-ae-dubai-offers"
    retailer = "Organic Foods & Café"
    max_items = len(REVIEWED)

    def parse(self, page, slug, observed):
        uuid, sku, suffix, raw_name, name, size, filename = REVIEWED[slug]
        p = _detail(page, uuid, slug)
        if p.get("sku") != sku or p.get("name", "").strip() != raw_name:
            raise ValueError("Organic Foods product changed")
        if p.get("notOrganic") is not (slug == "strawberries-200g1"):
            raise ValueError("Organic Foods organic classification changed")
        image = CDN + uuid + "/" + filename
        if not any(x.get("url") == image for x in p.get("images", [])):
            raise ValueError("Organic Foods image changed")
        stock, minimum = p.get("stock"), p.get("minStockToSell")
        # The weighed banana pack can report fractional inventory (kg), unlike
        # the reviewed unit-count products. Keep all other stock checks strict.
        if ((type(stock) is not int and not
             (slug == "chiquita-organic-banana-pack" and type(stock) is float))
                or type(minimum) is not int or minimum < 0):
            raise ValueError("Organic Foods stock missing")
        stock = Decimal(str(stock))
        if not stock.is_finite():
            raise ValueError("Organic Foods stock missing")
        if stock <= 0 or stock < minimum or p["discount"] is None:
            return None
        d = p["discount"]
        try:
            regular, sale = Decimal(str(p["price"])), Decimal(str(d["price"]))
        except (KeyError, InvalidOperation) as exc:
            raise ValueError("Organic Foods price missing") from exc
        if not regular.is_finite() or not sale.is_finite() or not (regular > sale > 0 and (regular-sale)*100 >= regular*5):
            return None
        if regular != regular.quantize(Decimal(".01")) or sale != sale.quantize(Decimal(".01")):
            raise ValueError("Organic Foods unexpected price precision")
        start, end = (datetime.strptime(d[k], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                      for k in ("start", "end"))
        now = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        if not start <= now <= end:
            return None
        local_end = end.astimezone(ZoneInfo("Asia/Dubai"))
        # The feed expiry is an inclusive market-local calendar day. A source
        # ending before midnight must never be displayed past its actual expiry.
        # Publish only through the last full local day and disclose the actual
        # retailer cutoff on the offer; do not misrepresent it as midnight.
        display_end = local_end.date()
        if (local_end.hour, local_end.minute, local_end.second) != (23, 59, 59):
            display_end -= timedelta(days=1)
            if now.astimezone(ZoneInfo("Asia/Dubai")).date() > display_end:
                return None
            name = name[:-1] + f"; retailer ends {local_end:%d %b %H:%M} Dubai)"

        return CrawledOffer(id=f"organic-foods-cafe-ae-{sku}-{suffix}", catalog_id=self.catalog_id,
            retailer=self.retailer, country=self.country, product_name=name, normal_price=f"{regular:.2f}",
            promo_price=f"{sale:.2f}", currency="AED", image_url=image, source_url=BASE+"/product/"+slug,
            observed_at=observed, valid_until=display_end.isoformat(), package_size=size, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        rows = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        matches = [r for r in rows if r["id"] == self.catalog_id]
        if len(matches) != 1 or matches[0].get("url") != BASE+"/" or matches[0].get("locations") != [LOCATION]:
            raise ValueError("Organic Foods catalog scope changed")

        def get(slug):
            page = http_get_text(BASE+"/product/"+slug)
            item = self.parse(page, slug, utc_now_iso())
            if item and not _image_live(item.image_url):
                raise ValueError("Organic Foods image unavailable")
            return item

        with ThreadPoolExecutor(max_workers=2) as pool:
            return [item for item in pool.map(get, REVIEWED) if item is not None]
