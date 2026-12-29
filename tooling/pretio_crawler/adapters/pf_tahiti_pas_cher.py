"""Tahiti Pas Cher public WooCommerce discounts, exact PDP prices and end dates."""
from __future__ import annotations

import json
import re
from datetime import date
from html import unescape
from time import sleep
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from ..models import CrawledOffer, truncate_text, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.tahitipascher.pf"
CATALOG = BASE + "/catalogue-du-moment/"
PROMOTIONS = BASE + "/promotions/"
LOCATION = {"type": "country", "country_code": "PF", "country": "French Polynesia"}
PDP = re.compile(re.escape(BASE) + r"/boutique/(?:[a-z0-9-]+/)+")
IMAGE = re.compile(re.escape(BASE) + r"/wp-content/uploads/[0-9]+\.(?:png|jpe?g)")
REVIEWED = {
    "106808": ("obs24-tahiti-pas-cher-sapin-pop-up-blanc-rouge-1-5m", BASE + "/boutique/deco-noel/sapins/sapin-pop-up-blanc-rouge-1-5m/"),
    "102445": ("obs24-tahiti-pas-cher-miroir-ovale", BASE + "/boutique/ameublement/miroir-ovale/"),
    "099096": ("obs24-tahiti-pas-cher-bowling-bois", BASE + "/boutique/jouets/plein-air-jouets/bowling-bois/"),
    "100614": ("obs24-tahiti-pas-cher-jeux-de-constructions-la-ferme", BASE + "/boutique/jouets/creatif/jeux-de-constructions-la-ferme/"),
}


def _page(url):
    with urlopen(Request(url, headers={"User-Agent": "PretioCrawler/1.0", "Accept-Encoding": "identity"}), timeout=12) as r:
        if r.status != 200 or r.geturl() != url:
            raise ValueError("Tahiti Pas Cher URL changed")
        raw = r.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("Tahiti Pas Cher page exceeds limit")
    return raw.decode("utf-8")


def _integer(value):
    if not re.fullmatch(r"[1-9][0-9]{0,8}", str(value)):
        raise ValueError("Tahiti Pas Cher invalid price")
    return int(value)


def _visible(page, tag):
    pattern = (r"<" + tag + r' aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>'
               r'([0-9]+)<span class="woocommerce-Price-currencySymbol"[^>]*>F</span></bdi></span></' + tag + ">")
    found = re.search(pattern, page)
    return _integer(found[1]) if found else None


class _ImageUnavailable(ValueError):
    """Stop the bounded run rather than repeatedly probing unavailable images."""


class PfTahitiPasCherAdapter:
    name = "pf_tahiti_pas_cher"
    country = "PF"
    retailer = "Tahiti Pas Cher"
    catalog_id = "tahiti-pas-cher-pf-catalog"
    max_items = 12

    def parse(self, page, url, today, observed):
        products = []
        for raw in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S):
            products.extend(row for row in json.loads(raw).get("@graph", []) if row.get("@type") == "Product")
        if len(products) != 1:
            raise ValueError("Tahiti Pas Cher product identity not unique")
        p = products[0]
        sku, image = p.get("sku", ""), p.get("image", "")
        if (not PDP.fullmatch(url) or p.get("url") != url or p.get("@id") != url+"#product"
                or not isinstance(sku, str) or not re.fullmatch(r"\d{6}", sku)
                or not isinstance(image, str) or not IMAGE.fullmatch(image)
                or image.rsplit("/", 1)[-1].split(".")[0] != sku
                or sku in REVIEWED and REVIEWED[sku][1] != url):
            raise ValueError("Tahiti Pas Cher product URL/SKU/image mismatch")
        title = p.get("name")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Tahiti Pas Cher product name missing")
        offers = p.get("offers")
        if not isinstance(offers, list) or len(offers) != 1:
            raise ValueError("Tahiti Pas Cher offer ambiguous")
        o = offers[0]
        if (o.get("@type") != "Offer" or o.get("url") != url or o.get("priceCurrency") != "XPF"
                or o.get("seller", {}).get("name") != "TAHITI PAS CHER"
                or o.get("seller", {}).get("url") != BASE):
            raise ValueError("Tahiti Pas Cher offer identity mismatch")
        if o.get("availability") != "https://schema.org/InStock":
            return None
        specs = o.get("priceSpecification", [])
        normal = [s for s in specs if s.get("priceType") == "https://schema.org/ListPrice"]
        promo = [s for s in specs if "priceType" not in s]
        if len(normal) != 1 or len(promo) != 1:
            return None
        if any(s.get("@type") != "UnitPriceSpecification" or s.get("priceCurrency") != "XPF" for s in (normal[0], promo[0])):
            raise ValueError("Tahiti Pas Cher invalid price specification")
        old, new = _integer(normal[0]["price"]), _integer(promo[0]["price"])
        if old <= new or (old-new)*100 < old*5:
            return None
        end = o.get("priceValidUntil")
        if not isinstance(end, str) or promo[0].get("validThrough") != end or date.fromisoformat(end) < today:
            return None
        if (_integer(o["price"]) != new or _visible(page, "del") != old or _visible(page, "ins") != new
                or not re.search(r'<p class="stock in-stock">', page)):
            raise ValueError("Tahiti Pas Cher rendered price/stock mismatch")
        return CrawledOffer(id=REVIEWED.get(sku, ("tahiti-pas-cher-pf-"+sku, url))[0],
            catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
            product_name=truncate_text(title, 85)+" (prix indicatif, fret en sus)", normal_price=str(old),
            promo_price=str(new), currency="XPF", image_url=image, source_url=url, observed_at=observed,
            locations=[LOCATION.copy()], valid_until=end)

    def fetch(self, root, today):
        catalog = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != CATALOG or rows[0]["locations"] != [LOCATION]:
            raise ValueError("Tahiti Pas Cher catalog scope changed")
        feed = json.loads((root/"pretio/promos/highlights/global/PF.json").read_bytes())
        active = [r for r in feed["items"] if r["catalog_id"] == self.catalog_id and r.get("valid_until", "") >= today.isoformat()]
        if any(not PDP.fullmatch(r["source_url"]) or r["locations"] != [LOCATION] for r in active):
            raise ValueError("Tahiti Pas Cher prior item out of scope")
        urls = list(dict.fromkeys(r["source_url"] for r in active))
        if len(urls) > self.max_items:
            raise ValueError("Tahiti Pas Cher prior item count exceeds limit")
        # First re-check existing offers, then bounded discovery from official promo page.
        listing = _page(PROMOTIONS)
        links = list(dict.fromkeys(unescape(x) for x in re.findall(r'href="([^"]+)"', listing) if PDP.fullmatch(unescape(x))))
        if not links:
            raise ValueError("Tahiti Pas Cher promo page has no product links")
        urls.extend([link for link in links if link not in urls][:min(4, self.max_items-len(urls))])
        offers = []
        for url in urls:
            sleep(1)
            try:
                row = self.parse(_page(url), url, today, utc_now_iso())
                if row:
                    if not _image_live(row.image_url):
                        raise _ImageUnavailable("Tahiti Pas Cher individual image unavailable")
                    if row.id in {x.id for x in offers}:
                        raise ValueError("Tahiti Pas Cher duplicate SKU")
                    offers.append(row)
            except _ImageUnavailable:
                raise
            except HTTPError as exc:
                if exc.code in (403, 429, 503):
                    raise  # Stop on access limits; preserve active offers.
                if url in {r["source_url"] for r in active}:
                    raise
            except Exception:
                if url in {r["source_url"] for r in active}:
                    raise  # Preserve currently valid items on temporary source failure.
                # A newly discovered invalid item cannot invalidate verified existing rows.
        return offers
