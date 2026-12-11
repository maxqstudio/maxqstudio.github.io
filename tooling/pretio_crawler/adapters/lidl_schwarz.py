"""Reusable Schwarz Group Lidl adapter (parses data-grid-data JSON on lidl.*)."""
from __future__ import annotations

import html as html_mod
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..models import (
    CrawledOffer,
    canonical_country_location,
    format_price,
    http_get_text,
    slugify,
    truncate_text,
    utc_now_iso,
)


class LidlSchwarzAdapter:
    max_items = 20

    def __init__(
        self,
        *,
        name: str,
        country: str,
        catalog_id: str,
        retailer: str,
        currency: str,
        base_url: str,
        entry_urls: list[str],
        logo_url: str,
    ) -> None:
        self.name = name
        self.country = country
        self.catalog_id = catalog_id
        self.retailer = retailer
        self.currency = currency
        self.base_url = base_url.rstrip("/")
        self.entry_urls = entry_urls
        self.logo_url = logo_url

    def parse_html(
        self,
        page_html: str,
        *,
        locations: list[dict[str, str]],
        observed_at: str,
    ) -> list[CrawledOffer]:
        offers: list[CrawledOffer] = []
        seen_ids: set[str] = set()

        for raw_attr in re.findall(r'data-grid-data="([^"]+)"', page_html):
            try:
                obj = json.loads(html_mod.unescape(raw_attr))
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            price_obj = obj.get("price") or {}
            discount_obj = price_obj.get("discount") or {}
            # Skip UVP/recommended retail prices; keep genuine own-price reductions.
            if discount_obj.get("isRecommendedPrice") or price_obj.get("showRecommendedPrice"):
                continue

            cur_val = price_obj.get("price")
            old_val = discount_obj.get("deletedPrice") or price_obj.get("oldPrice")
            if cur_val is None or old_val is None:
                continue

            normal_str = format_price(old_val, decimals=2)
            promo_str = format_price(cur_val, decimals=2)
            if not normal_str or not promo_str:
                continue
            normal_dec, promo_dec = Decimal(normal_str), Decimal(promo_str)
            if normal_dec <= 0 or promo_dec <= 0 or promo_dec >= normal_dec:
                continue
            if (normal_dec - promo_dec) / normal_dec < Decimal("0.05"):
                continue

            title = truncate_text(str(obj.get("fullTitle") or obj.get("title") or ""), 120)
            canonical_path = str(obj.get("canonicalUrl") or "").strip()
            image_url = str(obj.get("image") or "").strip()
            if not title or not canonical_path or not image_url.startswith("https://"):
                continue

            source_url = (
                canonical_path
                if canonical_path.startswith("https://")
                else f"{self.base_url}/{canonical_path.lstrip('/')}"
            )
            pid = re.sub(r"[^A-Za-z0-9_-]", "", str(obj.get("productId") or "")) or slugify(title, 24)
            offer_id = f"lidl-{self.country.lower()}-{pid}-{slugify(title, 48)}"[:128]
            if offer_id in seen_ids:
                continue
            seen_ids.add(offer_id)

            packaging = (price_obj.get("packaging") or {}).get("text")
            package_size = truncate_text(str(packaging), 48) if packaging else None
            if package_size == "":
                package_size = None

            if self.country == "CH":
                discount_text = str(discount_obj.get("discountText") or "")
                if obj.get("multipack") or re.search(r"[+]|gratis", discount_text, re.IGNORECASE):
                    bundle = re.fullmatch(r"\s*(\d+)\s*\+\s*(\d+)\s+gratis\s*", discount_text, re.IGNORECASE)
                    keyfacts = obj.get("keyfacts") or {}
                    description = html_mod.unescape(str(keyfacts.get("description") or ""))
                    pack = re.search(
                        r"<li>\s*Pro\s+(\d+)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(ml|cl|l)\s*</li>",
                        description,
                        re.IGNORECASE,
                    )
                    if not bundle or not pack:
                        continue
                    paid, free = map(int, bundle.groups())
                    quantity = int(pack[1])
                    if paid < 1 or free < 1 or quantity != paid + free:
                        continue
                    package_size = f"{quantity} × {pack[2]} {pack[3]} ({paid}+{free} gratis)"
                    if len(package_size) > 48:
                        continue

            brand_raw = obj.get("brand")
            brand_name = brand_raw.get("name") if isinstance(brand_raw, dict) else brand_raw
            brand = truncate_text(str(brand_name), 80) if brand_name else None
            if brand == "":
                brand = None

            offers.append(
                CrawledOffer(
                    id=offer_id,
                    catalog_id=self.catalog_id,
                    retailer=self.retailer,
                    country=self.country,
                    product_name=title,
                    brand=brand,
                    package_size=package_size,
                    normal_price=normal_str,
                    promo_price=promo_str,
                    currency=self.currency,
                    image_url=image_url,
                    source_url=source_url,
                    logo_url=self.logo_url,
                    observed_at=observed_at,
                    locations=locations,
                )
            )

        offers.sort(key=lambda o: (round(o.discount_ratio, 4), o.id), reverse=True)
        return offers[: self.max_items]

    def fetch(self, root: Path, today: date) -> list[CrawledOffer]:
        del today
        locations = canonical_country_location(root, self.country)
        observed_at = utc_now_iso()
        merged: dict[str, CrawledOffer] = {}

        for url in self.entry_urls:
            try:
                page_html = http_get_text(url, timeout=20, max_bytes=2_500_000)
            except Exception:
                continue
            for offer in self.parse_html(
                page_html, locations=locations, observed_at=observed_at
            ):
                if offer.id not in merged:
                    merged[offer.id] = offer

        ranked = sorted(
            merged.values(),
            key=lambda o: (round(o.discount_ratio, 4), o.id),
            reverse=True,
        )
        return ranked[: self.max_items]


def make_ch_lidl_adapter() -> LidlSchwarzAdapter:
    return LidlSchwarzAdapter(
        name="ch_lidl",
        country="CH",
        catalog_id="lidl-ch-online-offers",
        retailer="Lidl Schweiz",
        currency="CHF",
        base_url="https://www.lidl.ch",
        entry_urls=["https://www.lidl.ch/de"],
        logo_url="https://www.lidl.ch/apple-touch-icon.png",
    )


def make_rs_lidl_adapter() -> LidlSchwarzAdapter:
    return LidlSchwarzAdapter(
        name="rs_lidl",
        country="RS",
        catalog_id="lidl-rs-country",
        retailer="Lidl Srbija",
        currency="RSD",
        base_url="https://www.lidl.rs",
        entry_urls=[
            "https://www.lidl.rs/",
            "https://www.lidl.rs/c/hrana-i-pice/s10068374",
        ],
        logo_url="https://www.lidl.rs/apple-touch-icon.png",
    )
