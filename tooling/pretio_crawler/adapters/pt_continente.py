"""Current public Continente Bazarão sales, scoped to the Lisbon home channel."""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from html import unescape
from pathlib import Path
from time import sleep
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..models import CrawledOffer, USER_AGENT, utc_now_iso

BASE = "https://www.continente.pt"
LISTING = BASE + "/oportunidades/"
CATALOG_URL = BASE + "/folhetos/"
BRAND_LISTING = BASE + "/casa-e-jardim/bazarao/"
PDP = re.compile(re.escape(BASE) + r"/produto/[a-z0-9-]+-([0-9]{7})\.html")
IMAGE = re.compile(re.escape(BASE) + r"/dw/image/v2/BDVS_PRD/on/demandware\.static/-/Sites-col-master-catalog/default/dw[0-9a-f]+/images/col/[0-9]{3}/([0-9]{7})-[a-z0-9-]+\.jpg\?sw=280&sh=280")
LOCATIONS = [{"type":"city","country_code":"PT","country":"Portugal",
              "province_code":"geonames:2267056","province":"Lisbon",
              "city_code":"geonames:2267057","city":"Lisbon"}]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Continente redirects require re-review")


def _get(url, limit):
    with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=15) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Continente unexpected response or redirect")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Continente response too large")
        return data.decode("utf-8")


def _image_live(url):
    if not IMAGE.fullmatch(url):
        return False
    try:
        with build_opener(_NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"}), timeout=8) as response:
            return (response.status == 200 and response.geturl() == url
                    and response.headers.get_content_type() == "image/jpeg"
                    and response.read(3) == bytes.fromhex("ffd8ff"))
    except (OSError, ValueError):
        return False


def _one(pattern, html):
    matches = re.findall(pattern, html, re.S)
    if len(matches) != 1:
        raise ValueError("Continente ambiguous or missing evidence")
    return matches[0]


def candidates(page):
    text = unescape(page)
    links = list(dict.fromkeys(re.findall(r'href="([^"]+)"', text)))
    urls = [(u, PDP.fullmatch(u).group(1)) for u in links if PDP.fullmatch(u) and "-bazarao-" in u]
    if not urls:
        raise ValueError("Continente listing missing Bazarão products")
    images = set(re.findall(r'https://www\.continente\.pt/dw/image/[^"<>\s]+', text))
    for url, sku in urls[:6]:
        exact = [i for i in images if IMAGE.fullmatch(i) and IMAGE.fullmatch(i).group(1) == sku]
        if len(exact) == 1:
            yield url, sku, exact[0]


def discover_candidates(page):
    """Use the linked official brand category when rotating opportunity cards disappear."""
    try:
        reviewed = list(candidates(page))
    except ValueError as exc:
        if str(exc) != "Continente listing missing Bazarão products":
            raise
        reviewed = []
    if reviewed:
        return reviewed
    if f'href="{BRAND_LISTING}"' not in unescape(page):
        raise ValueError("Continente brand category is not linked")
    sleep(1)
    return list(candidates(_get(BRAND_LISTING, 5_000_000)))


def parse_offer(page, url, sku, image, today, observed):
    if not PDP.fullmatch(url) or PDP.fullmatch(url).group(1) != sku or not IMAGE.fullmatch(image) or IMAGE.fullmatch(image).group(1) != sku:
        raise ValueError("Continente URL/sku mismatch")
    if 'data-method-selected="home" data-default-channel="col_1500-392"' not in page or 'data-home-value="1500-392 Lisboa"' not in page:
        raise ValueError("Continente location changed")
    products = []
    for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        doc = json.loads(raw)
        if isinstance(doc, dict) and doc.get("@type") == "Product":
            products.append(doc)
    if len(products) != 1:
        raise ValueError("Continente exact product missing")
    p = products[0]
    if p.get("sku") != sku or p.get("mpn") != sku or p.get("brand", {}).get("name") != "Bazarão" or p.get("itemCondition") != "https://schema.org/NewCondition" or not p.get("name"):
        raise ValueError("Continente identity changed")
    if image.split("?")[0] not in {i.split("?")[0] for i in p.get("image", []) if isinstance(i, str)}:
        raise ValueError("Continente listing and detail image differ")
    o = p.get("offers", {})
    if o.get("@type") != "Offer" or o.get("url") != url or o.get("priceCurrency") != "EUR":
        raise ValueError("Continente offer binding changed")
    if o.get("availability") != "https://schema.org/InStock":
        return None
    dates = re.findall(r'Promoção válida de (\d\d/\d\d/\d{4}) a (\d\d/\d\d/\d{4})', page)
    if not dates:
        return None
    if len(set(dates)) != 1:
        raise ValueError("Continente promotion dates ambiguous")
    start, end = (datetime.strptime(s, "%d/%m/%Y").date() for s in dates[0])
    if o.get("priceValidUntil") != end.isoformat() or not start <= today <= end or (end-start).days > 90:
        return None
    page = unescape(page)
    current_raw, former_raw = _one(r'<span class="strike-through pwc-tile--price-dashed">\s*<span class="value pwc-tile--price-value" content="([0-9.]+)">\s*([0-9]+,[0-9]{2})€\s*</span>\s*</span>', page)
    # The content value is the current price; the visible crossed-out price is the former price.
    old, current = Decimal(former_raw.replace(",", ".")), Decimal(current_raw)
    shown = _one(r'<span class="pwc-tile--price-primary">\s*([0-9]+)<span class="decimalPrice">,([0-9]{2})€</span>\s*</span>', page)
    if Decimal(".".join(shown)) != current or Decimal(str(o.get("price"))) != current:
        raise ValueError("Continente visible/current price disagree")
    if current <= 0 or old <= current or (old-current)/old < Decimal("0.05"):
        return None
    return CrawledOffer(id="continente-pt-"+sku, catalog_id="continente-pt-country",
        retailer="Continente", country="PT", product_name=p["name"]+" (online, 1500-392 Lisboa; mínimo de compra)",
        normal_price=f"{old:.2f}", promo_price=f"{current:.2f}", currency="EUR", image_url=image,
        source_url=url, observed_at=observed, locations=[r.copy() for r in LOCATIONS], brand="Bazarão",
        valid_from=start.isoformat(), valid_until=end.isoformat())


class PtContinenteAdapter:
    name = "pt_continente"
    country = "PT"
    catalog_id = "continente-pt-country"
    retailer = "Continente"
    max_items = 12

    def fetch(self, root: Path, today: date):
        catalog = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())["items"]
        rows = [r for r in catalog if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != CATALOG_URL or rows[0]["locations"] != [{"type":"country","country_code":"PT","country":"Portugal"}]:
            raise ValueError("Continente catalog scope changed")
        old = json.loads((root/"pretio/promos/highlights/global/PT.json").read_bytes())["items"]
        old = {r["id"]: CrawledOffer(country="PT", **r) for r in old
               if r["catalog_id"] == self.catalog_id and (r.get("valid_until") or "") >= today.isoformat()}
        reviewed = discover_candidates(_get(LISTING, 5_000_000))
        fresh = {}
        for url, sku, image in reviewed:
            sleep(1)
            offer = parse_offer(_get(url, 2_500_000), url, sku, image, today, utc_now_iso())
            if offer is None:
                old.pop("continente-pt-"+sku, None)
            elif _image_live(image):
                fresh[offer.id] = offer
        if not fresh:
            return []
        # Preserve unrelated valid dated rows, without refreshing their observed_at.
        if len(old) > self.max_items:
            raise ValueError("Continente existing valid coverage exceeds cap")
        return list({**old, **fresh}.values())[:self.max_items]
