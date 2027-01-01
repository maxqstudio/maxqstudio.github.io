"""Refresh the independently reviewed Olímpica Colombia online appliance offer."""
from __future__ import annotations

import gzip
import io
import json
import re
from datetime import datetime, time, timedelta
from time import sleep
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from ..models import CrawledOffer, utc_now_iso

HOME = "https://www.olimpica.com/"
CATALOG = HOME + "landing-promos"
SLUG = "nevera-haceb-alc-404-se-mi-ti-r2"
PDP = HOME + SLUG + "/p"
TERMS = HOME + "terminos-y-condiciones-de-promociones"
IMAGE = "https://olimpica.vtexassets.com/arquivos/ids/2415062/7704353458282_01.jpg?v=639179066819430000"
NAME = "Nevera Haceb 404 Lt Brutos No Frost R2"
LOCATION = {"type": "country", "country_code": "CO", "country": "Colombia"}
SKU = "2322718"
HEADERS = {"User-Agent": "PretioCatalog/1.0", "Accept": "text/html,application/xhtml+xml"}
MAX_BYTES = 5_000_000


def _text(url):
    with urlopen(Request(url, headers=HEADERS), timeout=20) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Olímpica URL changed")
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Olímpica response too large")
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Olímpica decompressed response too large")
    return raw.decode("utf-8")


def _one(values):
    if len(values) != 1:
        raise ValueError("Olímpica ambiguous or absent field")
    return values[0]


def _cache(html, key):
    m = _one(list(re.finditer(re.escape(json.dumps(key)) + r"\s*:\s*", html)))
    value, _ = json.JSONDecoder().raw_decode(html[m.end():])
    if not isinstance(value, dict):
        raise ValueError("Olímpica invalid commerce object")
    return value


def _docs(html):
    return [json.loads(s) for s in re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S)]


def _offer(d, sku):
    if (d.get("@id") != PDP or d.get("name") != NAME or d.get("mpn") != SKU
            or d.get("sku") != sku or d.get("brand", {}).get("name") != "Haceb"
            or d.get("image") != IMAGE):
        raise ValueError("Olímpica product identity changed")
    agg = d["offers"]
    o = _one(agg["offers"])
    if (o.get("sku") != sku or o.get("seller", {}).get("name") != "Olimpica"
            or o.get("priceCurrency") != "COP" or agg.get("priceCurrency") != "COP"
            or agg.get("offerCount") != 1 or agg.get("lowPrice") != agg.get("highPrice")
            or o.get("price") != agg.get("lowPrice") or o.get("itemCondition") != "http://schema.org/NewCondition"):
        raise ValueError("Olímpica offer identity changed")
    return o


class CoOlimpicaAdapter:
    name = "co_olimpica"
    country = "CO"
    retailer = "Olímpica"
    catalog_id = "olimpica-co-promotions"
    max_items = 1

    def parse(self, home, detail, terms, observed, today):
        products = [row["item"] for d in _docs(home) if isinstance(d, dict) and d.get("@type") == "ItemList"
                    for row in d.get("itemListElement", []) if isinstance(row.get("item"), dict)
                    and row["item"].get("mpn") == SKU]
        if not products:
            return None
        a = _offer(_one(products), SKU)
        b = _offer(_one([d for d in _docs(detail) if isinstance(d, dict) and d.get("@type") == "Product"]), "0"+SKU)
        if any(o.get("availability") != "http://schema.org/InStock" for o in (a, b)):
            return None
        native = _cache(detail, "$Product:"+SLUG+".items.0.sellers.0.commertialOffer")
        if type(native.get("AvailableQuantity")) is not int or native["AvailableQuantity"] <= 0:
            return None
        normal, promo = native.get("ListPrice"), native.get("Price")
        if any(type(v) is not int for v in (normal, promo)):
            raise ValueError("Olímpica invalid price")
        if not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
            return None
        for label, value in (("listPrice", normal), ("sellingPrice", promo)):
            cached = _cache(home, "$Product:sp-"+SKU+".priceRange."+label)
            if cached.get("lowPrice") != value or cached.get("highPrice") != value:
                raise ValueError("Olímpica listing price mismatch")
        if a["price"] != promo or b["price"] != promo or native.get("PriceWithoutDiscount") != promo:
            raise ValueError("Olímpica detail price mismatch")
        expiry = native.get("PriceValidUntil")
        if not isinstance(expiry, str) or expiry != a.get("priceValidUntil") or expiry != b.get("priceValidUntil"):
            raise ValueError("Olímpica expiry mismatch")
        end = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        now = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        if end.tzinfo is None or now.tzinfo is None:
            raise ValueError("Olímpica missing timezone")
        local = end.astimezone(ZoneInfo("America/Bogota"))
        if end <= now or local.time() != time(0):
            return None
        last_day = local.date() - timedelta(days=1)
        if not (today <= last_day <= today + timedelta(days=31)):
            return None
        if not all(t.casefold() in terms.casefold() for t in ("nivel nacional", "Puntos Olímpica", "2 unidades")):
            raise ValueError("Olímpica coverage/terms changed")
        return CrawledOffer(id="olimpica-co-"+SKU, catalog_id=self.catalog_id, retailer=self.retailer,
                            country=self.country, product_name="Nevera Haceb 404 L No Frost R2 (online; Puntos Olímpica; entrega según zona)",
                            normal_price=str(normal), promo_price=str(promo), currency="COP", source_url=PDP,
                            image_url=IMAGE, observed_at=observed, brand="Haceb", package_size="404 L",
                            valid_until=last_day.isoformat(), locations=[LOCATION.copy()])

    def fetch(self, root, today):
        rows = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())["items"]
        c = _one([r for r in rows if r["id"] == self.catalog_id])
        if c["url"] != CATALOG or c["locations"] != [LOCATION] or c["status"] != "active":
            raise ValueError("Olímpica catalog scope changed")
        home = _text(HOME)
        sleep(1.1)
        detail = _text(PDP)
        sleep(1.1)
        terms = _text(TERMS)
        offer = self.parse(home, detail, terms, utc_now_iso(), today)
        if offer:
            sleep(1.1)
            with urlopen(Request(IMAGE, headers={**HEADERS, "Accept": "image/jpeg"}), timeout=10) as response:
                if (response.status != 200 or response.geturl() != IMAGE
                        or response.headers.get_content_type() != "image/jpeg"
                        or not response.read(16).startswith(b"\xff\xd8\xff")):
                    raise ValueError("Olímpica product image unavailable")
        return [offer] if offer else []
