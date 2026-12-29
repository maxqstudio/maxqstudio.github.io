"""Refresh reviewed Tía Ecuador online offers; no inferred campaign dates."""
from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP

from ..models import CrawledOffer, utc_now_iso
from .cl_super10 import _image_live

LISTING = "https://www.tia.com.ec/campa-as-marketing/ofertias"
LOCATION = {"country": "Ecuador", "type": "country", "country_code": "EC"}
REVIEWED = {'134618000': ('https://www.tia.com.ec/amoladora-4-1-2-800w-furius-ref-fg71-134618000.html',
               "AMOLADORA 4 1/2'' 800W FURIUS REF FG71",
               '106290',
               'https://www.tia.com.ec/media/catalog/product/f/g/fg71.png?width=265&height=265&canvas=265,265&optimize=medium&bg-color=255,255,255&fit=bounds&format=jpeg',
               'Furius amoladora 4 1/2 pulgadas 800W FG71 (web, tarjeta/efectivo)',
               '2026-12-28',
               '2027-01-10',
               '49.00',
               '24.90'),
 '139096000': ('https://www.tia.com.ec/afeitadora-corporal-para-ducha-phillips-ref-0515-139096000.html',
               'AFEITADORA CORPORAL PARA DUCHA PHILLIPS REF 0515',
               '94056',
               'https://www.tia.com.ec/media/catalog/product/m/s/ms_139096000-1.png_1739914652246.png?width=265&height=265&canvas=265,265&optimize=medium&bg-color=255,255,255&fit=bounds&format=jpeg',
               'Philips afeitadora corporal para ducha ref. 0515 (web, tarjeta/efectivo)',
               '2026-12-28',
               '2027-01-10',
               '79.01',
               '49.00'),
 '151983002': ('https://www.tia.com.ec/celular-redmi-a5-4gb-128gb-xiaomi-azul-151983002.html',
               'CELULAR REDMI A5 4GB/128GB XIAOMI AZUL',
               '168173',
               'https://www.tia.com.ec/media/catalog/product/m/s/ms_151983002_1_1.jpeg?width=265&height=265&canvas=265,265&optimize=medium&bg-color=255,255,255&fit=bounds',
               'Xiaomi Redmi A5 4GB/128GB azul (web, tarjeta/efectivo)',
               None,
               None,
               '199.00',
               '159.00'),
 '152922001': ('https://www.tia.com.ec/armario-3-puertas-2-cajones-el-bosque-fit-3-2-cafe-152922001.html',
               'ARMARIO 3 PUERTAS 2 CAJONES EL BOSQUE FIT 3.2 CAFE',
               '174516',
               'https://www.tia.com.ec/media/catalog/product/m/s/ms_152922001_1.jpeg_1757450420734.png?width=265&height=265&canvas=265,265&optimize=medium&bg-color=255,255,255&fit=bounds&format=jpeg',
               'El Bosque armario FIT 3.2 café, 3 puertas y 2 cajones (web, tarjeta/efectivo)',
               '2026-12-28',
               '2027-01-10',
               '179.00',
               '119.00'),
 '154849000': ('https://www.tia.com.ec/televisor-40-android-14-fhd-house-tv-ref-0030-154849000.html',
               "TELEVISOR 40'' ANDROID 14 FHD HOUSE TV REF 0030",
               '190885',
               'https://www.tia.com.ec/media/catalog/product/m/s/ms_154849000_1.jpeg?width=265&height=265&canvas=265,265&optimize=medium&bg-color=255,255,255&fit=bounds',
               'House TV 40 pulgadas Android 14 FHD ref. 0030 (web, tarjeta/efectivo)',
               None,
               None,
               '279.00',
               '209.00'),
 '155084000': ('https://www.tia.com.ec/aire-acondicionado-12000-btu-inverter-indurama-ref-3595-155084000.html',
               'AIRE ACONDICIONADO 12000 BTU INVERTER INDURAMA REF 3595',
               '192352',
               'https://www.tia.com.ec/media/catalog/product/a/c/ac_indurama_completo.png?width=265&height=265&canvas=265,265&optimize=medium&bg-color=255,255,255&fit=bounds&format=jpeg',
               'Indurama aire acondicionado inverter 12000 BTU ref. 3595 (web, tarjeta/efectivo)',
               '2026-12-28',
               '2027-01-10',
               '399.00',
               '339.00')}

def _page(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(request, timeout=15) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Tía product identity changed")
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("Tía response too large")
    return raw.decode("utf-8")


def _display_price(page, pid, label, prefix, kind):
    pattern = (r'<span class="price-label">' + re.escape(label)
               + r'</span>\s*<span\s+id="' + re.escape(prefix + pid)
               + r'"\s+data-price-amount="([0-9.]+)" data-price-type="'
               + re.escape(kind) + r'"[^>]*>\s*<span class="price">\$([0-9]+,[0-9]{2})</span>')
    rows = set(re.findall(pattern, page))
    if len(rows) != 1:
        raise ValueError("Tía price markup absent or inconsistent")
    amount, display = next(iter(rows))
    value = Decimal(display.replace(",", "."))
    if value <= 0 or Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) != value:
        raise ValueError("Tía price display mismatch")
    return value


class EcTiaAdapter:
    name = "ec_tia"
    country = "EC"
    retailer = "Tía"
    catalog_id = "tia-ec-ofertias"
    max_items = len(REVIEWED)

    def parse(self, page, sku, today, observed):
        url, title, pid, image, name, start, end, prior_normal, prior_promo = REVIEWED[sku]
        products = []
        for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S):
            doc = json.loads(raw)
            products.extend(n for n in doc.get("@graph", []) if n.get("@type") == "Product")
        if len(products) != 1:
            raise ValueError("Tía product is not unique")
        p = products[0]
        if (p.get("sku") != sku or p.get("url") != url or p.get("name") != title
                or p.get("image") != image.split("?")[0]
                or set(re.findall(r'data-product-sku="([^"]+)"', page)) != {sku}
                or set(re.findall(r'data-role="priceBox" data-product-id="(\d+)"', page)) != {pid}):
            raise ValueError("Tía reviewed product identity changed")
        offer = p.get("offers", {})
        if (offer.get("@type") != "Offer" or offer.get("url") != url or offer.get("priceCurrency") != "USD"
                or offer.get("seller", {}).get("name") != "TIA"
                or offer.get("availability") != "https://schema.org/InStock"
                or offer.get("itemCondition") != "https://schema.org/NewCondition"):
            raise ValueError("Tía seller, currency or stock changed")
        normal = _display_price(page, pid, "Precio habitual", "old-price-", "oldPrice")
        promo = _display_price(page, pid, "Precio Especial", "product-price-", "finalPrice")
        if Decimal(offer["price"]) != promo:
            raise ValueError("Tía structured price mismatch")
        if normal <= promo or 100 * (normal - promo) < 5 * normal:
            return None
        # Store PDP metadata routinely gives a one-year priceValidUntil. This is NOT a
        # campaign date. Preserve known flyer dates only for the same pair, within its
        # original dates; otherwise rely on the observed-24h policy.
        dated = (start and end and start <= today.isoformat() <= end
                 and normal == Decimal(prior_normal) and promo == Decimal(prior_promo))
        return CrawledOffer(id=("tia-ec-oferwow-" if dated else "obs24-tia-ec-") + sku,
            catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
            product_name=name, normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="USD",
            image_url=image, source_url=url, observed_at=observed, locations=[LOCATION.copy()],
            valid_from=start if dated else None, valid_until=end if dated else None)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != [LOCATION]:
            raise ValueError("Tía catalog scope changed")
        feed = json.loads((root / "pretio/promos/highlights/global/EC.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id:
                sku = row["id"].rsplit("-", 1)[-1]
                if sku not in REVIEWED or row["source_url"] != REVIEWED[sku][0] or row["locations"] != [LOCATION]:
                    raise ValueError("Tía unreviewed prior item")
        def one(sku):
            row = self.parse(_page(REVIEWED[sku][0]), sku, today, utc_now_iso())
            if row and not _image_live(row.image_url):
                raise ValueError("Tía exact image unavailable")
            return row
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [r for r in pool.map(one, REVIEWED) if r]
