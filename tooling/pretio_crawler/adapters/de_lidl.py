"""Refresh reviewed Lidl Germany online offers from exact official product cards."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from ..models import CrawledOffer, USER_AGENT, canonical_country_location, http_get_text, utc_now_iso

BASE = "https://www.lidl.de"
CATALOG = BASE + "/c/online-prospekte/s10005610/"
REVIEWED = {
    100410726: ("silvercrest-vakuumierer-kunststoff-sv-130-c7", "SILVERCREST® Vakuumierer Kunststoff »SV 130 C7«",
                "SILVERCREST Vakuumierer SV 130 C7", "gcp26c61731ba794a5fa4f00dbc1fedc1d3.png"),
    100408539: ("silvercrest-milchaufschaeumer-smsp-500-a1", "SILVERCREST® Milchaufschäumer »SMSP 500 A1«",
                "SILVERCREST Milchaufschäumer SMSP 500 A1", "gcp8cebaeaebd1345a29cdc9dc69a48aea2.jpg"),
}


class _Cards(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []

    def handle_starttag(self, tag, attrs):
        for key, raw in attrs:
            if key != "data-grid-data" or not raw:
                continue
            data = json.loads(raw)
            self.rows.extend(x for x in (data if isinstance(data, list) else [data]) if isinstance(x, dict))


def _money(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("Lidl DE malformed price")
    try:
        result = Decimal(str(value))
        if not result.is_finite() or result < 0 or result != result.quantize(Decimal("0.01")):
            raise ValueError("Lidl DE malformed price")
        return result
    except InvalidOperation as exc:
        raise ValueError("Lidl DE malformed price") from exc


def _instant(raw):
    result = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Lidl DE timezone missing")
    return result.astimezone(timezone.utc)


def _image_live(url):
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"}), timeout=8) as r:
        data = r.read(16)
        mime = r.headers.get_content_type()
        return r.status == 200 and r.geturl() == url and (
            (mime == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n")) or
            (mime in ("image/jpeg", "image/jpg") and data.startswith(b"\xff\xd8\xff")))


class DeLidlAdapter:
    name = "de_lidl"
    country = "DE"
    catalog_id = "lidl-de-country"
    retailer = "Lidl"
    max_items = len(REVIEWED)

    def parse_html(self, page_html, sku, *, locations, observed_at):
        slug, title, name, filename = REVIEWED[sku]
        path = f"/p/{slug}/p{sku}"
        image = BASE + "/assets/" + filename
        parser = _Cards()
        parser.feed(page_html)
        rows = [x for x in parser.rows if x.get("productId") == sku]
        if len(rows) != 1:
            raise ValueError("Lidl DE reviewed identity absent or ambiguous")
        item = rows[0]
        zones = item.get("zones") or {}
        zone = zones.get("DE1") or {}
        if (item.get("fullTitle") != title or item.get("canonicalUrl") != path or
                item.get("image") != image or image not in [x.get("image") for x in item.get("imageList_V1", [])] or
                set(zones) != {"DE1"} or zone.get("id") != "DE1" or zone.get("zone") != "DE National" or
                item.get("isUsedProduct") is not False or item.get("multipack") is not False or
                item.get("timezoneId") != "Europe/Berlin" or item.get("preventSelling") is not False):
            raise ValueError("Lidl DE identity, image, or national scope mismatch")
        stock = item.get("stockAvailability") or {}
        if not isinstance(item.get("online"), bool) or not isinstance(stock.get("onlineAvailable"), bool):
            raise ValueError("Lidl DE availability metadata missing")
        if not item["online"] or not stock["onlineAvailable"]:
            return None
        if stock.get("minOrderableQuantity") != 1 or zone.get("statusOnlineActual") != "ONLINE":
            raise ValueError("Lidl DE order conditions changed")
        p = item.get("price") or {}
        zp = zone.get("currentPrice") or {}
        if p != zp:
            raise ValueError("Lidl DE national price mismatch")
        if "discount" not in p:
            return None
        d = p.get("discount") or {}
        if not all(isinstance(d.get(k), bool) for k in ("fromRecommendedPrice", "fromNormalPriceForLidlPlus", "showFrom", "showUpTo", "showDiscount")):
            raise ValueError("Lidl DE discount metadata missing")
        if (d.get("fromRecommendedPrice") is not False or d.get("fromNormalPriceForLidlPlus") is not False or
                d.get("showFrom") is not False or d.get("showUpTo") is not False or d.get("showDiscount") is not True or
                p.get("variantsHaveDifferentPrices") is not False or p.get("currencyCode") != "EUR"):
            return None
        normal, promo = _money(p.get("oldPrice")), _money(p.get("price"))
        if normal != _money(d.get("deletedPrice")):
            raise ValueError("Lidl DE own-price reference mismatch")
        if not (normal > promo > 0 and (normal-promo) * 100 >= normal * 5):
            return None
        if not all(isinstance(p.get(k), str) for k in ("startDate", "endDate", "endDateExclusive")):
            return None
        start, end, exclusive = (_instant(p[k]) for k in ("startDate", "endDate", "endDateExclusive"))
        now = _instant(observed_at)
        berlin = ZoneInfo("Europe/Berlin")
        local_end = end.astimezone(berlin)
        if (not start <= now < exclusive or end + timedelta(seconds=1) != exclusive or
                (local_end.hour, local_end.minute, local_end.second, local_end.microsecond) != (23, 59, 59, 0)):
            return None
        shipping = zone.get("deliveryCharges") or {}
        if shipping.get("freeDelivery") is not False or _money(shipping.get("homeDeliveryCharge")) <= 0:
            raise ValueError("Lidl DE delivery terms changed")
        return CrawledOffer(id=f"lidl-de-{sku}", catalog_id=self.catalog_id, retailer=self.retailer,
                           country=self.country, product_name=name + " (online; zzgl. Versand)",
                           normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="EUR",
                           image_url=image, source_url=BASE+path, observed_at=observed_at, locations=locations,
                           brand="SILVERCREST", valid_from=start.astimezone(berlin).date().isoformat(),
                           valid_until=local_end.date().isoformat(), logo_url=BASE+"/apple-touch-icon.png")

    def fetch(self, root: Path, today):
        del today
        locations = canonical_country_location(root, self.country)
        catalogs = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        matches = [x for x in catalogs["items"] if x.get("id") == self.catalog_id]
        if len(matches) != 1 or matches[0].get("url") != CATALOG or matches[0].get("locations") != locations:
            raise ValueError("Lidl DE catalog contract changed")
        # Never overwrite an unrelated manual offer in this catalog.
        feed = json.loads((root / "pretio/promos/highlights/global/DE.json").read_bytes())
        if any(x["catalog_id"] == self.catalog_id and x["id"] not in {f"lidl-de-{sku}" for sku in REVIEWED}
               for x in feed["items"]):
            raise ValueError("Lidl DE unreviewed prior item")
        offers = []
        for sku, (slug, *_) in REVIEWED.items():
            time.sleep(1.1)
            page = http_get_text(f"{BASE}/p/{slug}/p{sku}", timeout=18)
            offer = self.parse_html(page, sku, locations=locations, observed_at=utc_now_iso())
            if offer:
                time.sleep(1.1)
                if not _image_live(offer.image_url):
                    raise ValueError("Lidl DE individual product image unavailable")
                offers.append(offer)
        return offers
