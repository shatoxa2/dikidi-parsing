"""Public DIKIDI service catalog parser.

Adapted from dikidi_pokrasote/dikidi_parser.py.
Works with public pages only — no authentication, cookies, or undocumented write API.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("dikidi.parser")


def clean_text(element: Any) -> str:
    return element.get_text(" ", strip=True) if element else ""


def parse_detail(view_html: str) -> dict[str, Any]:
    """Extract description and staff from a service detail view HTML."""
    soup = BeautifulSoup(view_html, "html.parser")
    description_node = (
        soup.select_one(".description-full-content")
        or soup.select_one(".description-short")
    )
    description = description_node.get_text("\n", strip=True) if description_node else ""

    staff = []
    for master in soup.select("a.master"):
        name = clean_text(master.select_one(".name"))
        role = clean_text(master.select_one(".title"))
        if name:
            staff.append(f"{name}" + (f" — {role}" if role else ""))

    return {
        "description": description,
        "staff_or_specialist": " | ".join(staff),
        "booking_available": bool(soup.select_one("a.master.can-book, .book")),
    }


def load_catalog(html: str) -> list[dict[str, Any]]:
    """Extract embedded catalog JSON from DIKIDI public page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one(".newrecord2[data-options]")
    if not root:
        raise ValueError("Public catalog data-options container was not found")
    options = json.loads(root["data-options"])
    category_list = options.get("step_data", {}).get("list")
    if not isinstance(category_list, list):
        raise ValueError("Public catalog's step_data.list was not found")
    return category_list


def number_or_blank(value: Any) -> int | float | str:
    if value is None or value == "":
        return ""
    try:
        number = float(value)
        return int(number) if number.is_integer() else number
    except (TypeError, ValueError):
        return ""


def format_duration(minutes: Any) -> str:
    if minutes is None or minutes == "":
        return ""
    try:
        value = int(float(minutes))
    except (TypeError, ValueError):
        return str(minutes)
    hours, mins = divmod(value, 60)
    parts = []
    if hours:
        parts.append(f"{hours} ч")
    if mins or not parts:
        parts.append(f"{mins} м")
    return " ".join(parts)


def extract_company_id(url: str) -> str | None:
    """Extract numeric company ID from a DIKIDI URL like https://dikidi.ru/172199?..."""
    match = re.search(r"dikidi\.ru/(\d+)", url)
    return match.group(1) if match else None


@dataclass
class ParsedService:
    service_id: str
    service_name: str
    category: str
    subcategory: str
    category_path: str
    price: int | float | str
    price_min: int | float | str
    price_max: int | float | str
    price_text: str
    currency: str
    duration_minutes: int | float | str
    duration_text: str
    description: str
    service_url: str
    staff_or_specialist: str
    variants: str
    booking_available: str
    source_url: str
    scraped_at: str
    extraction_status: str
    extraction_notes: str


@dataclass
class ParsedProfile:
    dikidi_id: str
    dikidi_url: str
    company_name: str
    address: str | None = None
    phone: str | None = None
    description: str | None = None
    categories: list[dict[str, Any]] = field(default_factory=list)
    services: list[ParsedService] = field(default_factory=list)
    scraped_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    total_services: int = 0
    services_with_price: int = 0


class DikidiParser:
    """Parser for public DIKIDI service catalog pages."""

    SERVICE_INFO_URL = "https://dikidi.ru/ru/mobile/ajax/newrecord/service_info/"

    def __init__(
        self,
        timeout: int = 30,
        retries: int = 3,
        delay: float = 0.25,
        user_agent: str = "Mozilla/5.0 (compatible; dikidi-parser/1.0)",
    ) -> None:
        self.timeout = timeout
        self.retries = retries
        self.delay = delay
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept-Language": "ru-RU,ru;q=0.9",
            }
        )

    def _request_with_retries(self, url: str, *, params: dict | None = None) -> requests.Response:
        last: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
                response.raise_for_status()
                return response
            except requests.RequestException as exc:
                last = exc
                logger.warning("Attempt %s/%s failed for %s: %s", attempt, self.retries, url, exc)
                if attempt < self.retries:
                    time.sleep(min(2 ** (attempt - 1), 8))
        raise RuntimeError(f"Request failed after {self.retries} attempts: {url}: {last}")

    def parse(self, url: str) -> ParsedProfile:
        """Parse a public DIKIDI profile page and return structured data."""
        logger.info("Starting parse: %s", url)

        company_id = extract_company_id(url)
        if not company_id:
            raise ValueError(f"Could not extract company ID from URL: {url}")

        # Fetch landing page
        landing = self._request_with_retries(url)
        catalog = load_catalog(landing.text)

        # Extract company name from page title or meta
        soup = BeautifulSoup(landing.text, "html.parser")
        title_node = soup.select_one("title")
        company_name = clean_text(title_node) if title_node else f"Dikidi {company_id}"

        categories = []
        raw_services: list[tuple[dict[str, Any], dict[str, Any]]] = []

        for category in catalog:
            cat_name = str(category.get("name") or category.get("category_value") or "")
            services = category.get("services") or []
            categories.append(
                {
                    "category_id": category.get("id", ""),
                    "category": cat_name,
                    "subcategory": "",
                    "category_path": cat_name,
                    "services_found": len(services),
                    "source_url": url,
                }
            )
            for service in services:
                raw_services.append((category, service))

        logger.info(
            "Discovered %s categories and %s service placements", len(categories), len(raw_services)
        )

    def parse(self, url: str) -> ParsedProfile:
        """Parse a public DIKIDI profile page and return structured data."""
        logger.info("Starting parse: %s", url)

        company_id = extract_company_id(url)
        if not company_id:
            raise ValueError(f"Could not extract company ID from URL: {url}")

        # Fetch landing page
        landing = self._request_with_retries(url)
        catalog = load_catalog(landing.text)

        # Extract company name from page title or meta
        soup = BeautifulSoup(landing.text, "html.parser")
        title_node = soup.select_one("title")
        company_name = clean_text(title_node) if title_node else f"Dikidi {company_id}"

        categories = []
        raw_services: list[tuple[dict[str, Any], dict[str, Any]]] = []

        for category in catalog:
            cat_name = str(category.get("name") or category.get("category_value") or "")
            services = category.get("services") or []
            categories.append(
                {
                    "category_id": category.get("id", ""),
                    "category": cat_name,
                    "subcategory": "",
                    "category_path": cat_name,
                    "services_found": len(services),
                    "source_url": url,
                }
            )
            for service in services:
                raw_services.append((category, service))

        logger.info(
            "Discovered %s categories and %s service placements", len(categories), len(raw_services)
        )

        scraped_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        parsed_services: list[ParsedService] = []
        errors: list[dict[str, str]] = []

        for position, (category, service) in enumerate(raw_services, 1):
            sid = str(service.get("company_service_id") or service.get("id") or "")
            detail: dict[str, Any] = {}
            status, notes = "ok", ""

            try:
                response = self._request_with_retries(
                    self.SERVICE_INFO_URL,
                    params={"company_id": company_id, "service_id": sid, "lang": "ru"},
                )
                payload = response.json()

                if payload.get("error", {}).get("code") not in (0, None):
                    raise RuntimeError(str(payload.get("error")))

                detail = parse_detail(payload.get("data", {}).get("view", ""))
                if not detail.get("description"):
                    status, notes = "description_empty", "No description in public response."

                time.sleep(max(0, self.delay))

            except Exception as exc:
                status, notes = "detail_error", str(exc)
                errors.append(
                    {
                        "stage": "service_detail",
                        "service_id": sid,
                        "url": url,
                        "error_or_warning": notes,
                    }
                )
                logger.exception("service_id=%s detail extraction failed", sid)

            price = number_or_blank(service.get("cost", service.get("price")))
            is_from = bool(service.get("floating"))
            price_text = ("от " if is_from and price != "" else "") + (
                f"{price} RUB" if price != "" else ""
            )
            duration = number_or_blank(service.get("time"))
            cat_name = str(category.get("name") or category.get("category_value") or "")

            parsed_services.append(
                ParsedService(
                    service_id=sid,
                    service_name=service.get("name", ""),
                    category=cat_name,
                    subcategory="",
                    category_path=cat_name,
                    price=price,
                    price_min=price if is_from else "",
                    price_max="",
                    price_text=price_text,
                    currency="RUB" if price != "" else "",
                    duration_minutes=duration,
                    duration_text=format_duration(duration),
                    description=detail.get("description", ""),
                    service_url="",
                    staff_or_specialist=detail.get("staff_or_specialist", ""),
                    variants="",
                    booking_available="yes"
                    if detail.get("booking_available")
                    else ("no" if status == "ok" else ""),
                    source_url=url,
                    scraped_at=scraped_at,
                    extraction_status=status,
                    extraction_notes=notes,
                )
            )

        with_price = sum(1 for r in parsed_services if r.price != "")
        with_description = sum(1 for r in parsed_services if r.description)

        return ParsedProfile(
            dikidi_id=company_id,
            dikidi_url=url,
            company_name=company_name,
            categories=categories,
            services=parsed_services,
            scraped_at=scraped_at,
            total_services=len(parsed_services),
            services_with_price=with_price,
        )