"""Refresh reviewed ZED online single-item promotions."""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from html import unescape

from urllib.request import Request, urlopen

from ..models import CrawledOffer, USER_AGENT, http_get_text, utc_now_iso

BASE = "https://www.zed.com.ro"
LISTING = BASE + "/collections/reduceri"
LOCATION = {"type": "country", "country_code": "RO", "country": "Romania"}
# Exact reviewed SKU, product path, package size, barcode and product image hash.
REVIEWED = {
    "E8700216804936": ("ariel-all-in-one-pods-color-capsule-laundry-detergent-65-washes-e8700216804936", "Ariel All in One PODS Color, 65 spălări – detergent capsule", "Ariel", "65 capsules", "8700216804936", "50719a9074cd1447a3113cb1ac41346ff777ae1b102c9017bf6320967bb09898"),
    "E5941200003482": ("ground-coffee-kronung-alintaroma-250-g", "Jacobs Krönung Alintaroma, 250 g – cafea măcinată", "Jacobs", "250 g", "5941200003482", "0a3177847d188013829f002dc3e18ac91c55157990c33c777db6d256356eb50b"),
    "ZP-PTPXNX88N4": ("lindt-lindor-asortate-337-g-praline", "Lindt Lindor asortate, 337 g – praline", "Lindt", "337 g", None, "9700edbf37614e219e75b5d10ec819ae30a63253e12d71c1e740b1cae225bfd9"),
    "ZP-YW6NNCG1PV": ("sanitary-pads-ultra-normal-size-1-40-pcs", "Always Ultra Normal, mărimea 1, 40 buc – absorbante", "Always", "40 pcs", None, "fc1e30e266422ef53bbf8ce002d5139c5abc5965c01590a617fb5682232f716a"),
    "ZP-JQTCTC3TZZ": ("praline-375-grame", "Ferrero Rocher, 30 buc, 375 g – praline", "Ferrero Rocher", "375 g / 30 pcs", None, "c9d0a2dda302f17ce71b21ff7895f944d1e2cca830c6c7e04e730bbb0233cbdd"),
}


def _one(pattern, text):
    matches = re.findall(pattern, text, re.S)
    if len(matches) != 1:
        raise ValueError("ZED missing or ambiguous offer")
    return matches[0]


def _text(html):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


def _money(value):
    if not re.fullmatch(r"[0-9]+,[0-9]{2}", value):
        raise ValueError("ZED malformed RON price")
    return Decimal(value.replace(",", "."))


def _image_live(url):
    # Same ordinary HTTP client identity as the retailer product-page request.
    try:
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"}), timeout=8) as r:
            data = r.read(16)
            return (r.status == 200 and r.geturl() == url and
                    r.headers.get_content_type() == "image/webp" and
                    data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    except Exception:
        return False


class RoZedAdapter:
    name = "ro_zed"
    country = "RO"
    catalog_id = "zed-ro-online-reduceri"
    retailer = "ZED"
    max_items = len(REVIEWED)

    def parse(self, listing, detail, sku, observed):
        slug, title, brand, size, barcode, image_id = REVIEWED[sku]
        path = "/products/" + slug
        url = BASE + path
        image = f"{BASE}/img/{image_id[:2]}/{image_id}-800.webp"
        # The text anchor is unique; the image anchor for this card has no title text.
        card = _one(r'<a class="line-clamp-2[^"]*" href="' + re.escape(path) +
                    r'">(.{1,240}?</a>\s*</div>\s*<div class="mt-4 flex flex-col">.{1,1700}?)<div class="relative mt-auto', listing)
        if (not card.startswith(title + "</a>") or
                "Cel mai mic preț din ultimele 30 de zile" not in card or
                "Pachet de " in card):
            raise ValueError("ZED product identity, reference price or package changed")
        promo = _money(_one(r'<span class="text-ink type-price">([0-9]+,[0-9]{2}) lei</span>', card))
        normal = _money(_one(r'<s class="text-muted">([0-9]+,[0-9]{2}) lei</s>', card))
        payloads = [json.loads(raw) for raw in re.findall(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', detail, re.S)]
        products = [p for p in payloads if isinstance(p, dict) and p.get("@type") == "Product"]
        if len(products) != 1:
            raise ValueError("ZED product structured identity unavailable")
        product = products[0]
        offer = product.get("offers", {})
        if (product.get("sku") != sku or product.get("name") != title or
                product.get("@id") != url + "#product" or product.get("gtin13") != barcode or
                product.get("brand") != {"@type":"Brand", "name":brand} or
                image not in product.get("image", []) or offer.get("url") != url or
                offer.get("availability") != "https://schema.org/InStock" or
                offer.get("priceCurrency") != "RON" or offer.get("price") != f"{promo:.2f}" or
                offer.get("shippingDetails", {}).get("shippingDestination", {}).get("addressCountry") != "RO"):
            raise ValueError("ZED product stock, location, currency, identity or price mismatch")
        start = _one(r'<h1[^>]*>(.*?)</h1>', detail)
        if _text(start) != title:
            raise ValueError("ZED visible product title mismatch")
        section = _text(detail[detail.index("<h1"):detail.index("<h1")+12000])
        if (f"{promo:.2f}".replace(".", ",") + " lei " + f"{normal:.2f}".replace(".", ",") + " lei" not in section or
                f"Prețul anterior, {normal:.2f}".replace(".", ",") + " lei, este cel mai mic preț din ultimele 30 de zile" not in section or
                "În stoc" not in section or "Adaugă în coș" not in section):
            raise ValueError("ZED displayed price or availability mismatch")
        if not (normal > promo > 0 and (normal-promo)*100 >= normal*5):
            return None
        return CrawledOffer(id="obs24-zed-ro-"+sku.lower(), catalog_id=self.catalog_id,
                            retailer=self.retailer, country="RO", brand=brand, package_size=size,
                            barcode=barcode, product_name=title+" (online; preț anterior 30 zile; transport separat)",
                            normal_price=f"{normal:.2f}", promo_price=f"{promo:.2f}", currency="RON",
                            source_url=url, image_url=image, observed_at=observed, locations=[LOCATION.copy()])

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0].get("url") != LISTING or rows[0].get("locations") != [LOCATION]:
            raise ValueError("ZED catalog URL or location changed")
        feed = json.loads((root / "pretio/promos/highlights/global/RO.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in {"obs24-zed-ro-"+sku.lower() for sku in REVIEWED} or row["locations"] != [LOCATION]):
                raise ValueError("ZED unreviewed prior item")
        listing = http_get_text(LISTING)
        offers = []
        for sku, (slug, *_) in REVIEWED.items():
            time.sleep(1.1)
            row = self.parse(listing, http_get_text(BASE+"/products/"+slug), sku, utc_now_iso())
            if row:
                time.sleep(1.1)
                if not _image_live(row.image_url):
                    raise ValueError("ZED exact product image unavailable")
                offers.append(row)
        return offers
