"""Official ALDI Nord Germany promo adapter (non-UVP own-price reductions only)."""
from __future__ import annotations

import html as html_mod
import json
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from ..models import (
    CrawledOffer,
    canonical_country_location,
    format_price,
    http_get_text,
    slugify,
    truncate_text,
    utc_now_iso,
)

OFFERS_URL = "https://www.aldi-nord.de/angebote.html"
LOGO_URL = "https://www.aldi-nord.de/favicon.ico"


class DeAldiNordAdapter:
    name = "de_aldi_nord"
    country = "DE"
    catalog_id = "aldi-nord-de-country"
    retailer = "ALDI Nord"
    max_items = 20

    def parse_html(
        self,
        page_html: str,
        *,
        locations: list[dict[str, str]],
        observed_at: str,
    ) -> list[CrawledOffer]:
        # Current-week tiles can remain online after their offer ends. Match each
        # rendered price pair to the official structured offer dates and availability.
        match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', page_html, re.S)
        if match is None:
            raise ValueError("ALDI Nord offer metadata missing")
        data = json.loads(match.group(1))
        responses = json.loads(data["props"]["pageProps"]["apiData"])
        current = [entry[1]["res"]["algoliaDataMap"] for entry in responses
                   if entry[0] == "OFFER_GET" and entry[1]["req"].get("week") == "current"]
        if len(current) != 1:
            raise ValueError("ALDI Nord current-week offer metadata missing or ambiguous")
        by_slug = {}
        for product in current[0].values():
            slug = product.get("productSlug")
            if not isinstance(slug, str) or not slug:
                continue
            if slug in by_slug:
                raise ValueError("ALDI Nord duplicate product slug")
            by_slug[slug] = product
        market_day = datetime.fromisoformat(observed_at.replace("Z", "+00:00")).astimezone(
            ZoneInfo("Europe/Berlin")
        ).date()
        offers: list[CrawledOffer] = []
        seen_ids: set[str] = set()
        tiles = re.split(r'(?=<div class="product-tile")', page_html)[1:]

        for tile in tiles:
            # Skip manufacturer-suggested UVP/MSRP comparisons; keep only ALDI own-price cuts.
            if re.search(
                r'data-testid="tag-cross-price-strike-label"[^>]*>\s*UVP\s*<',
                tile,
                re.I,
            ):
                continue

            cur_m = re.search(r'data-testid="tag-current-price-amount">([0-9.,]+)', tile)
            old_m = re.search(
                r'data-testid="tag-cross-price-label"><span>([0-9.,]+)</span>', tile
            )
            name_m = re.search(r'data-testid="product-name">([^<]+)<', tile)
            href_m = re.search(r'href="(https://www\.aldi-nord\.de/produkt/[^"]+)"', tile)
            img_m = re.search(r'data-testid="image"[^>]+src="(https://[^"]+)"', tile)
            if not (cur_m and old_m and name_m and href_m and img_m):
                continue

            normal_str = format_price(old_m.group(1), decimals=2)
            promo_str = format_price(cur_m.group(1), decimals=2)
            if not normal_str or not promo_str:
                continue
            normal_dec, promo_dec = Decimal(normal_str), Decimal(promo_str)
            if (normal_dec <= 0 or promo_dec <= 0 or promo_dec >= normal_dec
                    or (normal_dec - promo_dec) / normal_dec < Decimal("0.05")):
                continue

            brand_m = re.search(r'data-testid="brand-name">([^<]+)<', tile)
            unit_m = re.search(r'data-testid="tag-sales-unit">([^<]+)<', tile)

            brand = truncate_text(html_mod.unescape(brand_m.group(1)), 80) if brand_m else None
            if brand == "":
                brand = None
            raw_name = truncate_text(html_mod.unescape(name_m.group(1)), 120)
            package_size = (
                truncate_text(html_mod.unescape(unit_m.group(1)), 48) if unit_m else None
            )
            if package_size == "":
                package_size = None

            source_url = html_mod.unescape(href_m.group(1)).strip()
            image_url = html_mod.unescape(img_m.group(1)).strip()
            if not image_url.startswith("https://"):
                continue

            slug = source_url.rsplit("/", 1)[-1].removesuffix(".html")
            product = by_slug.get(slug)
            if (not product or product.get("isAvailable") is not True
                    or product.get("isComingSoon") is not False or product.get("isRecall") is not False):
                continue
            current_price = product.get("currentPrice") or {}
            current_strike = current_price.get("strikePrice") or {}
            if (format_price(str(current_price.get("priceValue")), decimals=2) != promo_str
                    or format_price(str(current_strike.get("strikePriceValue")), decimals=2) != normal_str):
                continue
            date_pairs = set()
            for promotion in product.get("promotionPrices", []):
                strike = promotion.get("strikePrice") or {}
                if (format_price(str(promotion.get("priceValue")), decimals=2) != promo_str
                        or format_price(str(strike.get("strikePriceValue")), decimals=2) != normal_str):
                    continue
                try:
                    start = date.fromisoformat(promotion["validFromLocalDate"])
                    end = date.fromisoformat(promotion["validUntilLocalDate"])
                except (KeyError, TypeError, ValueError):
                    continue
                if start <= market_day <= end:
                    date_pairs.add((start.isoformat(), end.isoformat()))
            if len(date_pairs) != 1:
                continue
            valid_from, valid_until = date_pairs.pop()

            sku_m = re.search(r"-(\d+)\.html$", source_url)
            sku = sku_m.group(1) if sku_m else slugify(raw_name, 32)
            offer_id = f"aldi-nord-de-{sku}-{slugify(raw_name, 48)}"[:128]
            if offer_id in seen_ids:
                continue
            seen_ids.add(offer_id)

            offers.append(
                CrawledOffer(
                    id=offer_id,
                    catalog_id=self.catalog_id,
                    retailer=self.retailer,
                    country=self.country,
                    product_name=raw_name,
                    brand=brand,
                    package_size=package_size,
                    normal_price=normal_str,
                    promo_price=promo_str,
                    currency="EUR",
                    image_url=image_url,
                    source_url=source_url,
                    logo_url=LOGO_URL,
                    observed_at=observed_at,
                    locations=locations,
                    valid_from=valid_from,
                    valid_until=valid_until,
                )
            )

        offers.sort(key=lambda o: (round(o.discount_ratio, 4), o.id), reverse=True)
        return offers[: self.max_items]

    def fetch(self, root: Path, today: date) -> list[CrawledOffer]:
        del today
        locations = canonical_country_location(root, self.country)
        observed_at = utc_now_iso()
        page_html = http_get_text(OFFERS_URL, timeout=20, max_bytes=3_000_000)
        return self.parse_html(page_html, locations=locations, observed_at=observed_at)
