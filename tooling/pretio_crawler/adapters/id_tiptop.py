"""Official TIP TOP Supermarket promo adapter (Rawamangun online outlet only)."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..models import (
    CrawledOffer,
    load_location_country,
    format_price,
    http_get_json,
    parse_iso_day,
    slugify,
    truncate_text,
    utc_now_iso,
)

PROXY_BASE = "https://shop.tiptop.co.id/api/proxy"
OUTLET_ID = "63bcfc340bcec42a8f284bfd"
OUTLET_SLUG = "rawamangun"
ONLINE_CONDITION = " (online Rawamangun; min. belanja Rp150.000)"
BARCODE_RE = re.compile(r"^\d{8,14}$")

def rawamangun_location(root: Path) -> list[dict[str, str]]:
    doc = load_location_country(root, "ID")
    province = next(p for p in doc["provinces"] if p["province_code"] == "31")
    city = next(c for c in province["cities"] if c["city_code"] == "31.75")
    return [{"type": "city", "country_code": doc["country_code"], "country": doc["country"],
             "province_code": province["province_code"], "province": province["province"],
             "city_code": city["city_code"], "city": city["city"]}]


def _regular_catalog(title: str) -> bool:
    return bool(re.search(r"\bPROMO (KATALOG|JSM)\b", title.upper())) and "MEMBER" not in title.upper()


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
        if outlet_id != OUTLET_ID or outlet_slug != OUTLET_SLUG or len(locations) != 1 or locations[0].get("city_code") != "31.75":
            raise ValueError("Unverified TIP TOP outlet or location")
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
                image_url = variant_img or (main_img if len(pricing_list) == 1 else "")

                for outlet_price in variant.get("pricing_stock_outlet") or []:
                    if outlet_price.get("outlet_id") != outlet_id:
                        continue
                    if outlet_price.get("available_stock") is not True or not str(outlet_price.get("stock", "")).isdigit() or int(outlet_price["stock"]) <= 0:
                        continue

                    raw_normal = outlet_price.get("price")
                    raw_promo = outlet_price.get("special_price")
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

                    start = parse_iso_day(outlet_price.get("special_from_date"))
                    end = parse_iso_day(outlet_price.get("special_to_date"))
                    if not all((start, end, promo_valid_from, promo_valid_until)):
                        continue
                    valid_from = max(start, promo_valid_from)
                    valid_until = min(end, promo_valid_until)
                    if not valid_from <= today_str <= valid_until:
                        continue

                    raw_barcode = str(
                        outlet_price.get("external_barcode")
                        or outlet_price.get("barcode")
                        or ""
                    ).strip()
                    barcode = raw_barcode if BARCODE_RE.fullmatch(raw_barcode) else None

                    sku = str(outlet_price.get("sku") or "")
                    if not re.fullmatch(r"[0-9]+", sku) or not re.fullmatch(r"https://assets\.tiptop\.co\.id/" + re.escape(sku) + r"[a-z]?\.jpg", image_url, re.I):
                        continue
                    condition = ONLINE_CONDITION
                    limit = outlet_price.get("max_qty_promo", 0)
                    if str(limit).isdigit() and int(limit) > 0:
                        condition = condition[:-1] + f"; maks. {int(limit)} pcs)"
                    display_name = truncate_text(_format_title_case(raw_name), 120 - len(condition)) + condition
                    package_size = truncate_text(variant_name, 48) if variant_name else None
                    offer_id = f"tiptop-id-{sku}-{slugify(raw_name, 52)}"[:128]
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
        for outlet in outlets:
            if (str(outlet.get("_id")) == OUTLET_ID
                    and str(outlet.get("name", "")).casefold() == OUTLET_SLUG
                    and "jakarta timur" in str(outlet.get("address", "")).casefold()
                    and outlet.get("is_deleted") is False and outlet.get("status") == 1):
                return OUTLET_ID, OUTLET_SLUG
        raise RuntimeError("Verified Rawamangun outlet unavailable")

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
                if start and end and start <= today_str <= end and _regular_catalog(str(pr.get("title", ""))):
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
        locations = rawamangun_location(root)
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
