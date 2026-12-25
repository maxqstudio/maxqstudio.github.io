"""Super10 Chile public Club 10 offers (explicit before/after prices and dates)."""
from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

from ..models import CrawledOffer, canonical_country_location, http_get_text, truncate_text, utc_now_iso

URL = "https://www.super10.cl/ofertas"
HEADING = "Ofertas exclusiva dictando tu RUT de socio club 10"
CONDITION = " (Club 10, RUT de socio; verifica disponibilidad local)"
CATEGORIES = {"A LUKA", "A 2 LUKAS", "A 3 LUKAS", "DESPENSA", "CONGELADOS",
              "LACTEOS", "PANADERÍA", "ASEO HOGAR", "ASEO PERSONAL", "MASCOTAS", "FRUNA", "BEBIDAS"}
IMAGE_URL = re.compile(r"https://images\.ctfassets\.net/63tonbtz0lhl/[A-Za-z0-9]+/[a-f0-9]+/(\d{13})\.(webp|png|jpe?g)")


def _money(value):
    # Only one explicit peso amount; reject multibuy, thresholds, and placeholders.
    if not isinstance(value, str) or not re.fullmatch(r"\$(?:[1-9]\d{0,2}(?:\.\d{3})*|[1-9]\d*)", value):
        return None
    return int(value[1:].replace(".", ""))


def _image_live(url: str) -> bool:
    try:
        with urlopen(Request(url, headers={"Accept": "image/*"}), timeout=8) as response:
            data = response.read(16)
            return response.status == 200 and response.geturl() == url and (
                (response.headers.get_content_type() == "image/webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
                or (response.headers.get_content_type() == "image/jpeg" and data.startswith(b"\xff\xd8\xff"))
                or (response.headers.get_content_type() == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
            )
    except Exception:
        return False


class ClSuper10Adapter:
    name = "cl_super10"
    country = "CL"
    catalog_id = "super10-country-cl"
    retailer = "Super10"
    max_items = 20

    def parse_html(self, page_html: str, *, today: date,
                   locations: list[dict[str, str]], observed_at: str) -> list[CrawledOffer]:
        if not re.search(r"<h1[^>]*>\s*" + re.escape(HEADING) + r"\s*</h1>", page_html):
            return []
        script = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_html, re.S)
        if not script:
            return []
        page = json.loads(script[1])["props"]["pageProps"]["page"]
        if page.get("titulo") != HEADING:
            return []
        rows = page["productos"]["offers"]
        if not isinstance(rows, list) or not isinstance(page["imagenesProductos"], list):
            return []
        images = {}
        image_counts = Counter()
        for entry in page["imagenesProductos"]:
            if not isinstance(entry, dict):
                continue
            fields = entry.get("fields") or {}
            ean = fields.get("ean")
            if not isinstance(ean, str) or not re.fullmatch(r"\d{13}", ean):
                continue
            image_counts[ean] += 1
            file = ((fields.get("imagen") or {}).get("fields") or {}).get("file") or {}
            raw = file.get("url")
            if not isinstance(raw, str):
                continue
            url = "https:" + raw if raw.startswith("//") else raw
            match = IMAGE_URL.fullmatch(url)
            if match and match[1] == ean and file.get("fileName") == url.rsplit("/", 1)[1]:
                images[ean] = url
        counts = Counter(row.get("ean") for row in rows if isinstance(row, dict) and isinstance(row.get("ean"), str))
        offers = []
        for position, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            ean = row.get("ean")
            if not isinstance(ean, str) or counts[ean] != 1 or image_counts[ean] != 1 or ean not in images:
                continue
            if row.get("category") not in CATEGORIES:
                continue
            normal, promo = _money(row.get("price")), _money(row.get("offer-price"))
            if normal is None or promo is None or promo >= normal or 100 * (normal - promo) < 5 * normal:
                continue
            try:
                start_raw, end_raw = row["date"].split(" al ")
                start, end = (datetime.strptime(value, "%d.%m.%Y").date() for value in (start_raw, end_raw))
            except (AttributeError, KeyError, ValueError):
                continue
            if not start <= today <= end:
                continue
            name, detail = row.get("name"), row.get("description")
            if not isinstance(name, str) or not isinstance(detail, str) or not name.strip() or not detail.strip():
                continue
            # Do not imply unqualified nationwide/ordinary pricing for special conditions.
            text = f"{name} {detail}"
            if re.search(r"\b(cerveza|vino|vodka|whisky|licor|pisco|ron|tabaco|cigarrillo|exclusiv[oa]|unipay|sólo|solo|desde|hasta|uvp|msrp)\b", text, re.I):
                continue
            title = truncate_text(text, 120 - len(CONDITION)) + CONDITION
            offers.append(CrawledOffer(
                id=f"super10-cl-{ean}-{start:%Y%m%d}-club", catalog_id=self.catalog_id,
                retailer=self.retailer, country=self.country, currency="CLP",
                product_name=title, normal_price=str(normal), promo_price=str(promo),
                image_url=images[ean], source_url=URL + (f"#product-{ean}" if position < 12 else ""),
                observed_at=observed_at, locations=locations, valid_from=start.isoformat(),
                valid_until=end.isoformat(),
            ))
        return offers[:self.max_items]

    def fetch(self, root: Path, today: date) -> list[CrawledOffer]:
        offers = self.parse_html(http_get_text(URL, max_bytes=2_500_000), today=today,
                                 locations=canonical_country_location(root, self.country),
                                 observed_at=utc_now_iso())
        with ThreadPoolExecutor(max_workers=4) as pool:
            return [offer for offer, live in zip(offers, pool.map(_image_live, (o.image_url for o in offers))) if live]
