"""Official TIP TOP Supermarket promo adapter (Jabodetabek provinces: 31, 32, 36)."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..models import (
    CrawledOffer,
    canonical_province_locations,
    format_price,
    http_get_json,
    parse_iso_day,
    slugify,
    truncate_text,
    utc_now_iso,
)

PROXY_BASE = "https://shop.tiptop.co.id/api/proxy"
LOGO_URL = "https://graph.facebook.com/244000162376462/picture?type=large"
PROVINCE_CODES = ["31", "32", "36"]  # DKI Jakarta, Jawa Barat, Banten
BARCODE_RE = re.compile(r"^\d{8,14}$")
PREFERRED_OUTLET_NAME = "rawamangun"


def _format_title_case(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if cleaned.isupper():
        words = []
        for token in cleaned.split(" "):
            if re.fullmatch(r"\d+(?:ML|GR|G|KG|L|PCS|S|LBR|PLY|PACK)", token, re.I):
                words.append(token.lower())
            elif len(token) <= 3 and token.isalpha() and token in {"UHT", "BBQ", "XXL", "XL", "S", "M", "L", "2IN1", "3IN1"}:
                words.append(token)
            else:
                words.append(token.capitalize())
        cleaned = " ".join(words)
    return truncate_text(cleaned, 120)


class IdTipTopAdapter:
    name = "id_tiptop"
    country = "ID"
    catalog_id = "tiptop-location-live"
    retailer = "TIP TOP"
    max_items = 20

    def parse_products(
        self,
        raw_products: list[dict[str, Any]],
        *,
        outlet_id: str,
        outlet_slug: str,
        promo_valid_from: str | None,
        promo_valid_until: str | None,
        locations: list[dict[str, str]],
        today: date,
        observed_at: str,
    ) -> list[CrawledOffer]:
        offers: list[CrawledOffer] = []
        seen_ids: set[str] = set()
        today_str = today.isoformat()

        for product in raw_products:
            raw_name = (product.get("name") or "").strip()
            if not raw_name:
                continue
            main_img = ((product.get("main_image") or {}).get("large_image") or "").strip()
            product_slug = slugify(raw_name, 90)
            source_url = f"https://shop.tiptop.co.id/outlet/{outlet_slug}/product/{product_slug}"

            pricing_list = (product.get("info_product") or {}).get("pricing_stock") or []
            for variant in pricing_list:
                variant_name = (variant.get("name") or "").strip()
                variant_img = (variant.get("image") or "").strip()
                image_url = variant_img if variant_img.startswith("https://") else main_img
                if not image_url.startswith("https://"):
                    continue

                for outlet_price in variant.get("pricing_stock_outlet") or []:
                    if outlet_price.get("outlet_id") != outlet_id:
                        continue
                    if outlet_price.get("available_stock") is False:
                        continue

                    raw_normal = outlet_price.get("price")
                    raw_promo = outlet_price.get("special_price") or outlet_price.get("discount_price")
                    if raw_normal is None or raw_promo is None:
                        continue

                    normal_str = format_price(raw_normal, decimals=0)
                    promo_str = format_price(raw_promo, decimals=0)
                    if not normal_str or not promo_str:
                        continue
                    normal_dec, promo_dec = Decimal(normal_str), Decimal(promo_str)
                    if normal_dec <= 0 or promo_dec <= 0 or promo_dec >= normal_dec:
                        continue
                    if (normal_dec - promo_dec) / normal_dec < Decimal("0.05"):
                        continue

                    valid_from = (
                        parse_iso_day(outlet_price.get("special_from_date"))
                        or promo_valid_from
                    )
                    valid_until = (
                        parse_iso_day(outlet_price.get("special_to_date"))
                        or parse_iso_day(outlet_price.get("promo_end_date"))
                        or promo_valid_until
                    )
                    if valid_until and valid_until < today_str:
                        continue
                    if valid_from and valid_until and valid_until < valid_from:
                        valid_from = None

                    raw_barcode = str(
                        outlet_price.get("external_barcode")
                        or outlet_price.get("barcode")
                        or ""
                    ).strip()
                    barcode = raw_barcode if BARCODE_RE.fullmatch(raw_barcode) else None

                    sku = re.sub(r"[^A-Za-z0-9_-]", "", str(outlet_price.get("sku") or product.get("_id") or ""))
                    if not sku:
                        continue
                    display_name = _format_title_case(raw_name)
                    package_size = truncate_text(variant_name, 48) if variant_name else None
                    offer_id = f"tiptop-id-{sku}-{slugify(display_name, 52)}"[:128]
                    if offer_id in seen_ids:
                        continue
                    seen_ids.add(offer_id)

                    offers.append(
                        CrawledOffer(
                            id=offer_id,
                            catalog_id=self.catalog_id,
                            retailer=self.retailer,
                            country=self.country,
                            product_name=display_name,
                            package_size=package_size,
                            barcode=barcode,
                            normal_price=normal_str,
                            promo_price=promo_str,
                            currency="IDR",
                            image_url=image_url,
                            source_url=source_url,
                            logo_url=LOGO_URL,
                            observed_at=observed_at,
                            valid_from=valid_from,
                            valid_until=valid_until,
                            locations=locations,
                        )
                    )

        offers.sort(
            key=lambda o: (
                o.barcode is not None,
                round(o.discount_ratio, 4),
                o.id,
            ),
            reverse=True,
        )
        return offers[: self.max_items]

    def _pick_outlet(self) -> tuple[str, str]:
        resp = http_get_json(f"{PROXY_BASE}/outlet", timeout=15)
        outlets = resp.get("data") or []
        if not outlets:
            raise RuntimeError("TIP TOP returned no outlets")
        chosen = outlets[0]
        for o in outlets:
            if PREFERRED_OUTLET_NAME in str(o.get("name") or "").lower():
                chosen = o
                break
        return str(chosen["_id"]), slugify(str(chosen.get("name") or "rawamangun"), 40)

    def _active_promos(self, today: date) -> list[dict[str, Any]]:
        today_str = today.isoformat()
        active: list[dict[str, Any]] = []
        first = http_get_json(f"{PROXY_BASE}/promo?page=1&limit=20", timeout=15)
        total_pages = min(int((first.get("paging") or {}).get("totalPage") or 1), 20)
        pages = [first.get("data") or []]
        for page in range(2, total_pages + 1):
            resp = http_get_json(f"{PROXY_BASE}/promo?page={page}&limit=20", timeout=15)
            rows = resp.get("data") or []
            if not rows:
                break
            pages.append(rows)
            # Stop early once promos are well in the past (> 60 days old).
            dates = [parse_iso_day(r.get("end_date")) for r in rows]
            valid_dates = [d for d in dates if d]
            if valid_dates and max(valid_dates) < f"{today.year}-01-01":
                break
        for rows in pages:
            for pr in rows:
                start = parse_iso_day(pr.get("start_date"))
                end = parse_iso_day(pr.get("end_date"))
                if end and end >= today_str and (not start or start <= today_str):
                    active.append(pr)
        # Prioritize PROMO KATALOG & PROMO JSM first.
        active.sort(
            key=lambda pr: (
                "KATALOG" in str(pr.get("title") or "").upper(),
                "JSM" in str(pr.get("title") or "").upper(),
                parse_iso_day(pr.get("end_date")) or "",
            ),
            reverse=True,
        )
        return active

    def fetch(self, root: Path, today: date) -> list[CrawledOffer]:
        locations = canonical_province_locations(root, self.country, PROVINCE_CODES)
        observed_at = utc_now_iso()
        outlet_id, outlet_slug = self._pick_outlet()
        promos = self._active_promos(today)
        if not promos:
            return []

        merged: dict[str, CrawledOffer] = {}
        for pr in promos[:4]:
            promo_id = pr.get("_id")
            if not promo_id:
                continue
            resp = http_get_json(
                f"{PROXY_BASE}/product-promo?page=1&limit=100&promoId={promo_id}&outletId={outlet_id}",
                timeout=20,
            )
            parsed = self.parse_products(
                resp.get("data") or [],
                outlet_id=outlet_id,
                outlet_slug=outlet_slug,
                promo_valid_from=parse_iso_day(pr.get("start_date")),
                promo_valid_until=parse_iso_day(pr.get("end_date")),
                locations=locations,
                today=today,
                observed_at=observed_at,
            )
            for offer in parsed:
                if offer.id not in merged:
                    merged[offer.id] = offer
            if len(merged) >= self.max_items * 2:
                break

        ranked = sorted(
            merged.values(),
            key=lambda o: (o.barcode is not None, round(o.discount_ratio, 4), o.id),
            reverse=True,
        )
        return ranked[: self.max_items]
