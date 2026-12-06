"""Shared data models, HTTP helpers, and location canonicalizers for Pretio crawler."""
from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class CrawledOffer:
    id: str
    catalog_id: str
    retailer: str
    country: str
    product_name: str
    normal_price: str
    promo_price: str
    currency: str
    image_url: str
    source_url: str
    observed_at: str
    locations: list[dict[str, str]]
    brand: str | None = None
    package_size: str | None = None
    barcode: str | None = None
    variant: str | None = None
    pack_count: int | None = None
    valid_from: str | None = None
    valid_until: str | None = None
    logo_url: str | None = None

    @property
    def is_countrywide(self) -> bool:
        return (
            len(self.locations) == 1
            and self.locations[0].get("type") == "country"
            and self.locations[0].get("country_code") == self.country
        )

    @property
    def discount_ratio(self) -> float:
        try:
            normal = Decimal(self.normal_price)
            promo = Decimal(self.promo_price)
            if normal <= 0 or promo >= normal:
                return 0.0
            return float((normal - promo) / normal)
        except InvalidOperation:
            return 0.0

    def to_v1_dict(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "id": self.id,
            "catalog_id": self.catalog_id,
            "retailer": self.retailer,
            "product_name": self.product_name,
            "normal_price": self.normal_price,
            "promo_price": self.promo_price,
            "currency": self.currency,
            "image_url": self.image_url,
            "source_url": self.source_url,
            "observed_at": self.observed_at,
        }
        for key, value in (
            ("brand", self.brand),
            ("package_size", self.package_size),
            ("valid_from", self.valid_from),
            ("valid_until", self.valid_until),
            ("logo_url", self.logo_url),
        ):
            if value is not None:
                doc[key] = value
        return doc

    def to_v2_dict(self) -> dict[str, Any]:
        doc = self.to_v1_dict()
        doc["locations"] = self.locations
        for key, value in (
            ("barcode", self.barcode),
            ("variant", self.variant),
            ("pack_count", self.pack_count),
        ):
            if value is not None:
                doc[key] = value
        return doc


@dataclass
class AdapterResult:
    adapter_name: str
    country: str
    catalog_id: str
    retailer: str
    status: str  # "ok" | "empty" | "error"
    offers: list[CrawledOffer] = field(default_factory=list)
    error: str | None = None
    duration_ms: int = 0


def utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def slugify(text: str, max_len: int = 80) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("-")
    return cleaned or "item"


def truncate_text(text: str, max_len: int) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rstrip()


def format_price(value: int | float | str | Decimal, *, decimals: int | None = None) -> str | None:
    try:
        dec = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        return None
    if dec < 0:
        return None
    if decimals is not None:
        quant = Decimal("1") if decimals == 0 else Decimal("1." + "0" * decimals)
        dec = dec.quantize(quant)
        return format(dec, "f")
    if dec == dec.to_integral_value():
        return str(dec.to_integral_value())
    return format(dec.normalize(), "f")


def parse_iso_day(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", raw.strip())
    if not m:
        return None
    try:
        date.fromisoformat(m.group(1))
        return m.group(1)
    except ValueError:
        return None


def http_get_text(
    url: str,
    *,
    timeout: int = 15,
    headers: dict[str, str] | None = None,
    max_bytes: int = 2_500_000,
) -> str:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json, text/html, */*"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(max_bytes).decode("utf-8", errors="ignore")


def http_get_json(
    url: str,
    *,
    timeout: int = 15,
    headers: dict[str, str] | None = None,
) -> Any:
    return json.loads(http_get_text(url, timeout=timeout, headers=headers))


def http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: int = 15,
    headers: dict[str, str] | None = None,
) -> Any:
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if headers:
        req_headers.update(headers)
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(2_500_000).decode("utf-8"))


def load_location_country(root: Path, country_code: str) -> dict[str, Any]:
    path = root / f"pretio/location/v2/{country_code}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_country_location(root: Path, country_code: str) -> list[dict[str, str]]:
    doc = load_location_country(root, country_code)
    return [
        {
            "type": "country",
            "country_code": doc["country_code"],
            "country": doc["country"],
        }
    ]


def canonical_province_locations(
    root: Path, country_code: str, province_codes: list[str]
) -> list[dict[str, str]]:
    doc = load_location_country(root, country_code)
    by_code = {p["province_code"]: p["province"] for p in doc.get("provinces", [])}
    rules: list[dict[str, str]] = []
    for code in province_codes:
        if code not in by_code:
            raise ValueError(f"Unknown province_code {code!r} for {country_code}")
        rules.append(
            {
                "type": "province",
                "country_code": doc["country_code"],
                "country": doc["country"],
                "province_code": code,
                "province": by_code[code],
            }
        )
    return rules
