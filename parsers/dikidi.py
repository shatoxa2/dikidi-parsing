"""Public DIKIDI service catalog parser.

Adapted from dikidi_pokrasote/dikidi_parser.py.
Works with public pages only — no authentication, cookies, or undocumented write API.

Parser flow (current DIKIDI site structure):
1. Fetch main profile page → extract company info via embedded data-options JSON
2. Fetch /services page → extract FULL service list from .service elements
   (each has name, category, price, duration, image, service_id, booking link)
3. Build complete ParsedProfile with services and categories
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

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


def normalize_image_url(url: str) -> str:
    """Normalize a DIKIDI image URL.

    - Removes ?size=s and similar query params so full-size images are used
    - For root-relative URLs (placeholders like /assets/...), prepend https://dikidi.net (no subdomain)
    - For protocol-relative URLs (//...), prepend https:
    - Absolute URLs are returned as-is (only query stripped)
    """
    if not url:
        return ""
    url = url.strip()
    if not url:
        return ""

    # Strip query parameters (?size=s, etc.)
    if "?" in url:
        url = url.split("?", 1)[0]

    # Protocol-relative URL //f2.dikidi.net/... -> https://f2.dikidi.net/...
    if url.startswith("//"):
        return "https:" + url

    # Root-relative URL /c51/... or /assets/... -> https://dikidi.net/...
    if url.startswith("/"):
        return "https://dikidi.net" + url

    # Already absolute — return as-is
    return url


def build_services_url(base_url: str, company_id: str) -> str:
    """Build the full services page URL.

    DIKIDI now serves services under a readable profile slug, e.g.
    https://dikidi.ru/ru/profile/manikyur_u_yulii_isaenko_2194094/services
    The /services page redirects (301) to that slug URL, so we fetch the slug
    variant directly.
    """
    # Try the readable profile-slug services URL first
    slug_url = f"https://dikidi.ru/ru/profile/{company_id}/services/"
    return slug_url


def parse_service_from_service_element(el: Any, base_url: str) -> dict[str, Any]:
    """Parse a single service from a .service element on the /services page.

    Structure:
    <div class="service" data-name="Бондирование ногтей" data-category="6284865">
        <img class="desktop" src="..."/>
        <div class="about">
            <div class="text-about">
                <a class="title" href="/ru/profile/.../service/23885043">Name</a>
                <div class="type">Маникюр</div>
            </div>
        </div>
        <div class="details">
            <div class="text-details">
                <div class="price">1 600 RUB</div>
                <div class="time">50 м</div>
            </div>
        </div>
    </div>
    """
    data_id = el.get("data-service-id") or el.get("data-id") or ""
    service_name = el.get("data-name") or ""
    category = el.get("data-category") or ""

    # Service URL + service_id from the title link
    link = el.select_one("a.title[href]")
    service_url = ""
    if link and link.get("href"):
        href = link["href"]
        service_url = urljoin(base_url, href)
        if not data_id:
            m = re.search(r"/service/(\d+)", href)
            if m:
                data_id = m.group(1)
    if not service_name and link:
        service_name = clean_text(link)

    # Image URL
    img_el = el.select_one("img.desktop[src], img.mobile[src], img[src]")
    image_url = ""
    if img_el:
        raw = img_el.get("src", "") or img_el.get("data-src", "")
        image_url = normalize_image_url(raw)

    # Category name from .type div (fall back to data-category)
    type_el = el.select_one(".type")
    category_name = clean_text(type_el) if type_el else ""

    # Price
    price_el = el.select_one(".price")
    price_text = clean_text(price_el) if price_el else ""
    price_match = re.search(r"(\d[\d\s]*)\s*RUB", price_text)
    price = ""
    is_from = bool(re.search(r"\bот\b", price_text, re.IGNORECASE))
    if price_match:
        price = number_or_blank(price_match.group(1).replace(" ", ""))

    # Duration
    time_el = el.select_one(".time")
    duration_text = clean_text(time_el) if time_el else ""
    duration_minutes = parse_duration_text(duration_text) if duration_text else ""

    price_text_formatted = (
        ("от " if is_from and price != "" else "")
        + (f"{price} RUB" if price != "" else "")
    )

    return {
        "service_id": str(data_id),
        "service_name": service_name,
        "category": category_name or category,
        "subcategory": "",
        "category_path": category_name or category,
        "price": price,
        "price_min": price if is_from else "",
        "price_max": "",
        "price_text": price_text_formatted,
        "currency": "RUB" if price != "" else "",
        "duration_minutes": duration_minutes,
        "duration_text": duration_text,
        "description": "",
        "service_url": service_url,
        "image_url": image_url,
        "staff_or_specialist": "",
        "variants": "",
        "booking_available": "yes",
        "source_url": base_url,
        "scraped_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "extraction_status": "ok",
        "extraction_notes": "",
    }


def parse_services_page(html: str, base_url: str) -> list[dict[str, Any]]:
    """Parse the /services page to get all services with images, prices, categories.

    Each .service element contains full service data.
    """
    soup = BeautifulSoup(html, "html.parser")
    services = []

    service_els = soup.select(".service")
    for el in service_els:
        svc = parse_service_from_service_element(el, base_url)
        if svc["service_name"]:
            services.append(svc)

    # Deduplicate by service_name (services page may contain duplicates)
    seen = set()
    unique = []
    for s in services:
        if s["service_name"] not in seen:
            seen.add(s["service_name"])
            unique.append(s)

    logger.info("Found %s unique services on /services page", len(unique))
    return unique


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
    image_url: str
    staff_or_specialist: str
    variants: str
    booking_available: str
    source_url: str
    scraped_at: str
    extraction_status: str
    extraction_notes: str
    category_id: str = ""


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

    def fetch_service_description(self, service_url: str, company_id: str = "", service_id: str = "") -> str:
        """Fetch a service detail page and extract its description.

        Returns description text or empty string if not found / on error.
        """
        if not service_id and service_url:
            m = re.search(r"/service/(\d+)", service_url)
            if m:
                service_id = m.group(1)
        # Build correct URL for service card: https://dikidi.ru/{id}?p=2.pi-ssm-si&s={service_id}
        if company_id and service_id:
            service_url = f"https://dikidi.ru/{company_id}?p=2.pi-ssm-si&s={service_id}"
        try:
            resp = self._request_with_retries(service_url)
            options = load_options(resp.text)
            view_html = options.get("step_data", {}).get("view", "")
            if view_html:
                view_soup = BeautifulSoup(view_html, "html.parser")
                desc_node = (
                    view_soup.select_one(".description-full-content")
                    or view_soup.select_one(".description-short")
                )
                if desc_node:
                    return desc_node.get_text("\n", strip=True)
        except Exception as exc:
            logger.warning("Could not fetch description for %s: %s", service_url, exc)
        return ""

    def parse(self, url: str, fetch_descriptions: bool = False) -> ParsedProfile:
        """Parse a public DIKIDI profile page and return structured data.

        Flow:
        1. Fetch main page → company info + prices/durations for visible services
        2. Fetch /services page → full service list with images
        3. Merge → complete service list with prices + images
        4. (Optional) Fetch each service card → description
        """
        logger.info("Starting parse: %s", url)

        company_id = extract_company_id(url)
        if not company_id:
            raise ValueError(f"Could not extract company ID from URL: {url}")

        self.company_id = company_id

        # === Step 1: Fetch main page — company info ===
        landing = self._request_with_retries(url)
        soup = BeautifulSoup(landing.text, "html.parser")

        company_name = ""
        address = None
        phone = None
        description = None

        # Try embedded data-options JSON for company info (may or may not be present)
        try:
            options = load_options(landing.text)
            step_data = options.get("step_data", {})
            company = step_data.get("company", {})
            if company:
                company_name = company.get("name") or company_name
                address = company.get("address") or address
                phones = company.get("phones", [])
                phone = phones[0] if phones else company.get("phone")
                description = company.get("description") or description
        except Exception as exc:
            logger.debug("No data-options company info on main page: %s", exc)

        # Fallback: <title>
        if not company_name:
            title_node = soup.select_one("title")
            company_name = clean_text(title_node) or f"Dikidi {company_id}"

        scraped_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

        # === Step 2: Fetch /services page for full list with images ===
        services_url = build_services_url(url, company_id)
        all_services: list[dict[str, Any]] = []

        try:
            services_page = self._request_with_retries(services_url)
            # Follow effective URL (the site may redirect to a slug URL)
            effective_base = str(services_page.url)
            all_services = parse_services_page(services_page.text, effective_base)
        except Exception as exc:
            logger.warning("Could not fetch /services page: %s", exc)

        # === Step 3: Build parsed services ===
        categories_map: dict[str, dict[str, Any]] = {}
        parsed_services: list[ParsedService] = []

        for svc in all_services:
            name = svc["service_name"]
            category = svc.get("category") or "Услуги"

            price_raw = svc.get("price", "")
            price_clean = number_or_blank(price_raw) if price_raw != "" else ""
            is_from = bool(re.search(r"\bот\b", str(price_raw), re.IGNORECASE)) if isinstance(price_raw, str) else False
            price_text = (
                ("от " if is_from and price_clean != "" else "")
                + (f"{price_clean} RUB" if price_clean != "" else "")
            )

            duration_raw = svc.get("duration_minutes", "")
            if isinstance(duration_raw, (int, float)):
                duration_minutes = int(duration_raw)
                duration_text = format_duration(duration_minutes)
            elif duration_raw != "":
                parsed_dur = parse_duration_text(str(duration_raw))
                duration_minutes = parsed_dur if isinstance(parsed_dur, (int, float)) else ""
                duration_text = (
                    format_duration(duration_minutes) if isinstance(duration_minutes, (int, float))
                    else str(duration_raw)
                )
            else:
                duration_minutes = ""
                duration_text = ""

            # Category grouping
            cat_key = category or "Услуги"
            if cat_key not in categories_map:
                categories_map[cat_key] = {
                    "category_id": str(len(categories_map) + 1),
                    "category": cat_key,
                    "subcategory": "",
                    "category_path": cat_key,
                    "services_found": 0,
                    "source_url": url,
                }
            categories_map[cat_key]["services_found"] += 1

            parsed_services.append(
                ParsedService(
                    service_id=svc["service_id"],
                    service_name=name,
                    category=cat_key,
                    subcategory="",
                    category_path=cat_key,
                    price=price_clean,
                    price_min=price_clean if is_from else "",
                    price_max="",
                    price_text=price_text,
                    currency="RUB" if price_clean != "" else "",
                    duration_minutes=duration_minutes,
                    duration_text=duration_text,
                    description="",
                    service_url=svc.get("service_url", ""),
                    image_url=svc.get("image_url", ""),
                    staff_or_specialist="",
                    variants="",
                    booking_available="yes",
                    source_url=url,
                    scraped_at=scraped_at,
                    extraction_status="ok",
                    extraction_notes="",
                    category_id=categories_map[cat_key]["category_id"],
                )
            )

        categories = list(categories_map.values())

        # Optional: fetch descriptions from individual service cards
        if fetch_descriptions:
            logger.info("Fetching descriptions for %s services...", len(parsed_services))
            for svc in parsed_services:
                if svc.service_id:
                    desc = self.fetch_service_description(
                        svc.service_url,
                        company_id=self.company_id,
                    )
                    if desc:
                        svc.description = desc
                        svc.extraction_notes += " description_from_card"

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
