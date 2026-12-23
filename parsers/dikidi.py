"""Public DIKIDI service catalog parser.

Adapted from dikidi_pokrasote/dikidi_parser.py.
Works with public pages only — no authentication, cookies, or undocumented write API.

Supports two page types:
1. Salon pages with embedded catalog JSON (step_data.list)
2. Master personal pages with services embedded in view HTML (.service elements)
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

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


def load_options(html: str) -> dict[str, Any]:
    """Extract embedded options JSON from DIKIDI public page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one(".newrecord2[data-options]")
    if not root:
        raise ValueError("Public catalog data-options container was not found")
    return json.loads(root["data-options"])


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


def parse_duration_text(text: str) -> int | str:
    """Parse duration from text like '50 м', '2 ч', '1 ч 30 м'."""
    if not text:
        return ""
    text = text.strip()
    total_minutes = 0
    match_h = re.search(r"(\d+)\s*ч", text)
    match_m = re.search(r"(\d+)\s*м", text)
    if match_h:
        total_minutes += int(match_h.group(1)) * 60
    if match_m:
        total_minutes += int(match_m.group(1))
    return total_minutes if total_minutes > 0 else text


def extract_company_id(url: str) -> str | None:
    """Extract numeric company ID from a DIKIDI URL like https://dikidi.ru/172199?..."""
    match = re.search(r"dikidi\.ru/(\d+)", url)
    return match.group(1) if match else None


def parse_service_from_element(el: Any, source_url: str) -> dict[str, Any]:
    """Parse a single service from a .service HTML element.

    Text format: "Name Category Price RUB Duration Записаться"
    Example: "Бондирование ногтей Маникюр 1 600 RUB 50 м Записаться"
    """
    data_id = el.get("data-id") or el.get("data-service-id") or ""
    full_text = clean_text(el)

    # Service URL — the element itself might be an <a> or contain one
    link = el.select_one("a[href]")
    service_url = ""
    if link and link.get("href"):
        href = link["href"]
        if href.startswith("/"):
            service_url = "https://dikidi.ru" + href
        else:
            service_url = href
    # If element itself is an <a> with href
    if not service_url and el.name == "a" and el.get("href"):
        href = el.get("href")
        service_url = "https://dikidi.ru" + href if href.startswith("/") else href

    # Service name — first link text or first part before category/price
    name_el = el.select_one("a")
    if name_el:
        service_name = clean_text(name_el)
    else:
        service_name = ""

    # Extract price (number before RUB)
    price_match = re.search(r"(\d[\d\s]*)\s*RUB", full_text)
    price = ""
    if price_match:
        price = number_or_blank(price_match.group(1).replace(" ", ""))

    # Check for "от" prefix
    is_from = bool(re.search(r"\bот\b", full_text, re.IGNORECASE))

    # Extract category — word between name and price
    category = ""
    # Pattern: Name CATEGORY Price RUB
    cat_match = re.search(
        r"(?:Маникюр|Педикюр|Окрашивание|Стрижка|Укладка|Ламинирование|Наращивание|Эпиляция|Массаж|Косметология|Брови|Ресницы|Смак|Уход|Сpas|SPAS|Другое)",
        full_text,
    )
    if cat_match:
        category = cat_match.group(0)

    # If we have a name but no category extracted from text, try to find it
    if not category and service_name:
        # Remove service name from text to find what's left
        remaining = full_text.replace(service_name, "", 1).strip()
        # First word of remaining could be category
        first_word = remaining.split()[0] if remaining.split() else ""
        if first_word and first_word not in ("RUB", "от", "Записаться"):
            category = first_word

    # Extract duration (number before м or ч)
    duration_minutes = parse_duration_text(full_text)
    duration_text = ""
    dur_match = re.search(r"(\d+\s*[чм](?:\s*\d+\s*м)?)", full_text)
    if dur_match:
        duration_text = dur_match.group(1)

    price_text = ("от " if is_from and price != "" else "") + (
        f"{price} RUB" if price != "" else ""
    )

    return {
        "service_id": str(data_id),
        "service_name": service_name,
        "category": category,
        "subcategory": "",
        "category_path": category,
        "price": price,
        "price_min": price if is_from else "",
        "price_max": "",
        "price_text": price_text,
        "currency": "RUB" if price != "" else "",
        "duration_minutes": duration_minutes,
        "duration_text": duration_text,
        "description": "",
        "service_url": service_url,
        "staff_or_specialist": "",
        "variants": "",
        "booking_available": "yes",
        "source_url": source_url,
        "scraped_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "extraction_status": "ok",
        "extraction_notes": "",
    }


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
    """Parser for public DIKIDI profile pages."""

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
        options = load_options(landing.text)
        step_data = options.get("step_data", {})

        # Extract company info
        company = step_data.get("company", {})
        company_name = clean_text(
            BeautifulSoup(landing.text, "html.parser").select_one("title")
        ) or company.get("name") or f"Dikidi {company_id}"

        address = company.get("address")
        phones = company.get("phones", [])
        phone = phones[0] if phones else company.get("phone")
        description = company.get("description") or ""

        scraped_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

        # Try to get services from step_data.list (salon catalog format)
        catalog_list = step_data.get("list")
        parsed_services: list[ParsedService] = []
        categories: list[dict[str, Any]] = []

        if isinstance(catalog_list, list) and len(catalog_list) > 0:
            logger.info("Found catalog list with %s categories", len(catalog_list))
            for category in catalog_list:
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
                        logger.exception("service_id=%s detail extraction failed", sid)

                    price = number_or_blank(service.get("cost", service.get("price")))
                    is_from = bool(service.get("floating"))
                    price_text = ("от " if is_from and price != "" else "") + (
                        f"{price} RUB" if price != "" else ""
                    )
                    duration = number_or_blank(service.get("time"))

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
        else:
            # Master personal page: parse services from view HTML .service elements
            logger.info("No catalog list found, parsing services from view HTML")
            view_html = step_data.get("view", "")
            if view_html:
                view_soup = BeautifulSoup(view_html, "html.parser")
                service_els = view_soup.select(".service")
                logger.info("Found %s service elements in view", len(service_els))

                # Group all services under one category
                cat_name = "Услуги"
                categories.append(
                    {
                        "category_id": "1",
                        "category": cat_name,
                        "subcategory": "",
                        "category_path": cat_name,
                        "services_found": len(service_els),
                        "source_url": url,
                    }
                )

                for el in service_els:
                    svc_data = parse_service_from_element(el, url)
                    parsed_services.append(
                        ParsedService(
                            service_id=svc_data["service_id"],
                            service_name=svc_data["service_name"],
                            category=svc_data["category"],
                            subcategory=svc_data["subcategory"],
                            category_path=svc_data["category_path"],
                            price=svc_data["price"],
                            price_min=svc_data["price_min"],
                            price_max=svc_data["price_max"],
                            price_text=svc_data["price_text"],
                            currency=svc_data["currency"],
                            duration_minutes=svc_data["duration_minutes"],
                            duration_text=svc_data["duration_text"],
                            description=svc_data["description"],
                            service_url=svc_data["service_url"],
                            staff_or_specialist=svc_data["staff_or_specialist"],
                            variants=svc_data["variants"],
                            booking_available=svc_data["booking_available"],
                            source_url=svc_data["source_url"],
                            scraped_at=svc_data["scraped_at"],
                            extraction_status=svc_data["extraction_status"],
                            extraction_notes=svc_data["extraction_notes"],
                        )
                    )

        with_price = sum(1 for r in parsed_services if r.price != "")
        with_description = sum(1 for r in parsed_services if r.description)

        logger.info(
            "Parse complete: %s services, %s with price, %s categories",
            len(parsed_services),
            with_price,
            len(categories),
        )

        return ParsedProfile(
            dikidi_id=company_id,
            dikidi_url=url,
            company_name=company_name,
            address=address,
            phone=phone,
            description=description,
            categories=categories,
            services=parsed_services,
            scraped_at=scraped_at,
            total_services=len(parsed_services),
            services_with_price=with_price,
        )