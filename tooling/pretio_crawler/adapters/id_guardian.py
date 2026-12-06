"""Official Guardian Indonesia promo adapter (Magento GraphQL, nationwide ID)."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..models import (
    CrawledOffer,
    canonical_country_location,
    format_price,
    http_post_json,
    parse_iso_day,
    slugify,
    truncate_text,
    utc_now_iso,
)

GRAPHQL_URL = "https://guardianindonesia.co.id/graphql"
PROMOTIONS_CATEGORY_UID = "MTcwNjc="
LOGO_URL = "https://guardianindonesia.co.id/venia-static-assets/icons/icon-192x192.png"
SIZE_RE = re.compile(r"\b(\d+(?:[.,]\d+)?\s?(?:ml|l|g|gr|kg|pcs|sachet|caps|tab|tablet|kaplet|strip|s))\b", re.I)

QUERY_TEMPLATE = """
query PromoProducts($uid: String!, $page: Int!, $size: Int!) {
  products(
    filter: { category_uid: { eq: $uid } }
    pageSize: $size
    currentPage: $page
  ) {
    items {
      name
      sku
      url_key
      special_from_date
      special_to_date
      small_image { url }
      price_range {
        minimum_price {
          regular_price { value currency }
          final_price { value currency }
          discount { amount_off percent_off }
        }
      }
    }
  }
}
"""


def _clean_product_name(raw_name: str) -> str:
    primary = raw_name.split("|", 1)[0]
    primary = re.sub(r"\s+", " ", primary).strip(" -–—")
    return truncate_text(primary, 120)


def _extract_package_size(name: str) -> str | None:
    m = SIZE_RE.search(name)
    if not m:
        return None
    size = re.sub(r"\s+", " ", m.group(1)).strip()
    return truncate_text(size, 48)


class IdGuardianAdapter:
    name = "id_guardian"
    country = "ID"
    catalog_id = "guardian-id-country"
    retailer = "Guardian"
    max_items = 20

    def parse_items(
        self,
        raw_items: list[dict[str, Any]],
        *,
        locations: list[dict[str, str]],
        today: date,
        observed_at: str,
    ) -> list[CrawledOffer]:
        offers: list[CrawledOffer] = []
        seen_ids: set[str] = set()
        today_str = today.isoformat()

        for item in raw_items:
            raw_name = (item.get("name") or "").strip()
            sku = re.sub(r"[^A-Za-z0-9_-]", "", str(item.get("sku") or ""))
            url_key = (item.get("url_key") or "").strip().strip("/")
            image_url = ((item.get("small_image") or {}).get("url") or "").strip()
            min_price = (item.get("price_range") or {}).get("minimum_price") or {}
            reg_val = (min_price.get("regular_price") or {}).get("value")
            fin_val = (min_price.get("final_price") or {}).get("value")
            currency = (min_price.get("final_price") or {}).get("currency") or "IDR"

            if not raw_name or not sku or not url_key or not image_url.startswith("https://"):
                continue
            if "placeholder" in image_url.lower():
                continue
            if currency != "IDR":
                continue

            normal_str = format_price(reg_val, decimals=0)
            promo_str = format_price(fin_val, decimals=0)
            if not normal_str or not promo_str:
                continue
            normal_dec, promo_dec = Decimal(normal_str), Decimal(promo_str)
            if normal_dec <= 0 or promo_dec <= 0 or promo_dec >= normal_dec:
                continue
            # Require at least a 5% discount for a highlight.
            if (normal_dec - promo_dec) / normal_dec < Decimal("0.05"):
                continue

            valid_from = parse_iso_day(item.get("special_from_date"))
            valid_until = parse_iso_day(item.get("special_to_date"))
            if valid_until and valid_until < today_str:
                continue
            if valid_from and valid_until and valid_until < valid_from:
                valid_from = None

            clean_name = _clean_product_name(raw_name)
            if not clean_name:
                continue
            offer_id = f"guardian-id-{sku}-{slugify(clean_name, 56)}"[:128]
            if offer_id in seen_ids:
                continue
            seen_ids.add(offer_id)

            offers.append(
                CrawledOffer(
                    id=offer_id,
                    catalog_id=self.catalog_id,
                    retailer=self.retailer,
                    country=self.country,
                    product_name=clean_name,
                    package_size=_extract_package_size(clean_name),
                    normal_price=normal_str,
                    promo_price=promo_str,
                    currency="IDR",
                    image_url=image_url,
                    source_url=f"https://guardianindonesia.co.id/{url_key}.html",
                    logo_url=LOGO_URL,
                    observed_at=observed_at,
                    valid_from=valid_from,
                    valid_until=valid_until,
                    locations=locations,
                )
            )

        # Prefer items valid beyond today, then highest discount percentage.
        offers.sort(
            key=lambda o: (
                bool(o.valid_until and o.valid_until > today_str),
                o.valid_until is not None,
                round(o.discount_ratio, 4),
                o.id,
            ),
            reverse=True,
        )
        return offers[: self.max_items]

    def fetch(self, root: Path, today: date) -> list[CrawledOffer]:
        locations = canonical_country_location(root, self.country)
        observed_at = utc_now_iso()
        collected: list[dict[str, Any]] = []
        for page in (1, 2, 3):
            payload = {
                "query": QUERY_TEMPLATE,
                "variables": {
                    "uid": PROMOTIONS_CATEGORY_UID,
                    "page": page,
                    "size": 30,
                },
            }
            resp = http_post_json(GRAPHQL_URL, payload, timeout=15)
            items = ((resp.get("data") or {}).get("products") or {}).get("items") or []
            if not items:
                break
            collected.extend(items)
        return self.parse_items(
            collected,
            locations=locations,
            today=today,
            observed_at=observed_at,
        )
