"""Reusable Schwarz Group Lidl adapter (parses data-grid-data JSON on lidl.*)."""
from __future__ import annotations

import html as html_mod
import json
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from ..models import (
    CrawledOffer,
    USER_AGENT,
    canonical_country_location,
    format_price,
    http_get_text,
    slugify,
    truncate_text,
    utc_now_iso,
)


_STORE_ZONES = {"CH": "Europe/Zurich", "RS": "Europe/Belgrade"}


def _active_store_dates(obj, country, observed_at):
    zone_name = _STORE_ZONES[country]
    start, end = obj.get("storeStartDate"), obj.get("storeEndDate")
    if (type(start) is not int or type(end) is not int or obj.get("store") is not True
            or obj.get("timezoneId") != zone_name or start > end):
        return None
    badges = (obj.get("stockAvailability") or {}).get("badgeInfoV2") or []
    if not any(isinstance(b, dict) and b.get("validFrom") == start and b.get("validUntil") == end
               and any(isinstance(x, dict) and x.get("type") == "IN_STORE_TODAY_DATE_RANGE"
                       for x in b.get("badges", [])) for b in badges):
        return None
    try:
        observed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        if observed.tzinfo is None or not start <= observed.timestamp() <= end:
            return None
        zone = ZoneInfo(zone_name)
        first = datetime.fromtimestamp(start, timezone.utc).astimezone(zone)
        last = datetime.fromtimestamp(end, timezone.utc).astimezone(zone)
        # Date-only feed must not extend a partial final day.
        if (last.hour, last.minute, last.second) != (23, 59, 59):
            return None
        return first.date().isoformat(), last.date().isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _image_live(url):
    try:
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"}), timeout=8) as r:
            raw = r.read(16)
            mime = r.headers.get_content_type()
            return r.status == 200 and r.geturl() == url and (
                (mime == "image/webp" and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
                or (mime in ("image/jpeg", "image/jpg") and raw.startswith(b"\xff\xd8\xff"))
                or (mime == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n")))
    except Exception:
        return False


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
            # These markets expose future weekly cards alongside today's discounts.
            dates = _active_store_dates(obj, self.country, observed_at)
            if dates is None:
                continue
            # Explicit own-price comparison only, not a member or suggested price.
            if (discount_obj.get("fromRecommendedPrice") is not False
                    or discount_obj.get("isRecommendedPrice") or price_obj.get("showRecommendedPrice")
                    or discount_obj.get("fromNormalPriceForLidlPlus") is True
                    or price_obj.get("currencyCode") != self.currency
                    or price_obj.get("variantsHaveDifferentPrices") is True):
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
            if urlsplit(image_url).hostname not in {urlsplit(self.base_url).hostname, "imgproxy-retcat.assets.schwarz"}:
                continue

            source_url = (
                canonical_path
                if canonical_path.startswith("https://")
                else f"{self.base_url}/{canonical_path.lstrip('/')}"
            )
            if urlsplit(source_url).hostname != urlsplit(self.base_url).hostname or not source_url.startswith(self.base_url + "/p/"):
                continue
            pid = re.sub(r"[^A-Za-z0-9_-]", "", str(obj.get("productId") or "")) or slugify(title, 24)
            offer_id = f"lidl-{self.country.lower()}-{pid}-{slugify(title, 48)}"[:128]
            if offer_id in seen_ids:
                continue
            seen_ids.add(offer_id)

            packaging = (price_obj.get("packaging") or {}).get("text")
            package_size = truncate_text(str(packaging), 48) if packaging else None
            if package_size == "":
                package_size = None
            if self.country == "CH" and package_size is None:
                keyfacts = obj.get("keyfacts") or {}
                size = keyfacts.get("supplementalDescription")
                if isinstance(size, str) and re.fullmatch(r"\d+(?:\s*[–-]\s*\d+)?\s*[x×]\s*\d+\s*cm", size):
                    package_size = truncate_text(size, 48)
                else:
                    size_match = re.search(r"<li>\s*Pro\s+(\d+(?:[.,]\d+)?\s*(?:ml|cl|l|g|kg))\s*</li>",
                                           html_mod.unescape(str(keyfacts.get("description") or "")), re.I)
                    if size_match:
                        package_size = size_match[1]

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
                    valid_from=dates[0],
                    valid_until=dates[1],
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
            page_html = http_get_text(url, timeout=20, max_bytes=2_500_000)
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
        selected = ranked[:self.max_items]
        for offer in selected:
            if not _image_live(offer.image_url):
                raise ValueError(f"{self.name}: individual product image unavailable")
        return selected


def make_ch_lidl_adapter() -> LidlSchwarzAdapter:
    return LidlSchwarzAdapter(
        name="ch_lidl",
        country="CH",
        catalog_id="lidl-ch-online-offers",
        retailer="Lidl Schweiz",
        currency="CHF",
        base_url="https://www.lidl.ch",
        entry_urls=[
            "https://www.lidl.ch/de",
            "https://www.lidl.ch/h/de-CH/trockenobst-nuesse/h10096210",
        ],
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
