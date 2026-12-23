"""Public DIKIDI service catalog parser.

Adapted from dikidi_pokrasote/dikidi_parser.py.
Works with public pages only — no authentication, cookies, or undocumented write API.

Parser flow:
1. Fetch main page → extract company info, prices, durations for visible services
2. Fetch /services page → extract FULL service list with images
3. Merge by service name → complete service list with prices + images
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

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


def build_services_url(base_url: str, company_id: str) -> str:
    """Build the full services page URL."""
    return f"https://dikidi.ru/ru/profile/services/{company_id}/"


def parse_service_from_main_element(el: Any, source_url: str) -> dict[str, Any]:
    """Parse a single service from a .service HTML element on the main page.

    Text format: "Name Category Price RUB Duration Записаться"
    Example: "Бондирование ногтей Маникюр 1 600 RUB 50 м Записаться"
    """
    data_id = el.get("data-id") or el.get("data-service-id") or ""
    full_text = clean_text(el)

    # Service URL
    link = el.select_one("a[href]")
    service_url = ""
    if link and link.get("href"):
        href = link["href"]
        service_url = urljoin("https://dikidi.ru", href)
    if not service_url and el.name == "a" and el.get("href"):
        service_url = urljoin("https://dikidi.ru", el.get("href"))

    # Extract service_id from URL if data-id not available (e.g. /services page)
    if not data_id and service_url:
        m = re.search(r"/service/(\d+)", service_url)
        if m:
            data_id = m.group(1)

    # Service name — first link text
    name_el = el.select_one("a")
    service_name = clean_text(name_el) if name_el else ""

    # Image URL
    img_el = el.select_one("img")
    image_url = img_el.get("src", "") if img_el else ""

    # Extract price (number before RUB)
    price_match = re.search(r"(\d[\d\s]*)\s*RUB", full_text)
    price = ""
    if price_match:
        price = number_or_blank(price_match.group(1).replace(" ", ""))

    # Check for "от" prefix
    is_from = bool(re.search(r"\bот\b", full_text, re.IGNORECASE))

    # Extract category
    category = ""
    cat_match = re.search(
        r"(?:Маникюр|Педикюр|Окрашивание|Стрижка|Укладка|Ламинирование|Наращивание|Эпиляция|Массаж|Косметология|Брови|Ресницы|Уход|Другое)",
        full_text,
    )
    if cat_match:
        category = cat_match.group(0)

    if not category and service_name:
        remaining = full_text.replace(service_name, "", 1).strip()
        first_word = remaining.split()[0] if remaining.split() else ""
        if first_word and first_word not in ("RUB", "от", "Записаться"):
            category = first_word

    # Extract duration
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
        "image_url": image_url,
        "staff_or_specialist": "",
        "variants": "",
        "booking_available": "yes",
        "source_url": source_url,
        "scraped_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "extraction_status": "ok",
        "extraction_notes": "",
    }


def parse_services_page(html: str, base_url: str) -> list[dict[str, Any]]:
    """Parse the full /services page to get all services with images, prices, categories.

    The /services page has .service elements with:
    - Full text: "Name Category Price RUB Duration Записаться"
    - <div class="type">Category</div>
    - <img alt="Name" src="...">
    - <a href="/service/..."> link
    """
    soup = BeautifulSoup(html, "html.parser")
    services = []

    # Method 1: Look for .service elements — each has full service data
    service_els = soup.select(".service")
    if service_els:
        for el in service_els:
            svc = parse_service_from_main_element(el, base_url)

            # Override image_url from img tag (parse_service_from_main_element already does this)
            img = el.select_one("img")
            if img:
                svc["image_url"] = img.get("src", "") or img.get("data-src", "")

            # Use <div class="type"> for cleaner category if available
            type_el = el.select_one(".type")
            if type_el:
                svc["category"] = clean_text(type_el)

            if svc["service_name"]:
                services.append(svc)

    # Method 2: Fallback — look for img tags with service-like alt text
    if not services:
        for img in soup.find_all("img"):
            alt = img.get("alt", "").strip()
            src = img.get("src", "") or img.get("data-src", "")

            if not alt or not src:
                continue
            if alt in ("", "Close", "Cookie settings"):
                continue
            if "/assets/" in src or "cookie" in src.lower() or "icon-" in src:
                continue

            service_url = ""
            parent = img.find_parent("a")
            if parent and parent.get("href"):
                service_url = urljoin(base_url, parent["href"])

            services.append({
                "service_name": alt,
                "image_url": src,
                "service_url": service_url,
                "price": "",
                "category": "",
                "duration_minutes": "",
                "duration_text": "",
                "service_id": "",
            })

    # Deduplicate by service_name (services page often has duplicates)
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
        # Extract service_id from URL if not provided
        if not service_id and service_url:
            import re as _re
            m = _re.search(r"/service/(\d+)", service_url)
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
        3. Merge by service name → complete service list with prices + images
        4. (Optional) Fetch each service card → description
        """
        logger.info("Starting parse: %s", url)

        company_id = extract_company_id(url)
        if not company_id:
            raise ValueError(f"Could not extract company ID from URL: {url}")

        self.company_id = company_id

        # === Step 1: Fetch main page ===
        landing = self._request_with_retries(url)
        options = load_options(landing.text)
        step_data = options.get("step_data", {})

        # Extract company info
        company = step_data.get("company", {})
        soup = BeautifulSoup(landing.text, "html.parser")
        title_node = soup.select_one("title")
        company_name = clean_text(title_node) or company.get("name") or f"Dikidi {company_id}"

        address = company.get("address")
        phones = company.get("phones", [])
        phone = phones[0] if phones else company.get("phone")
        description = company.get("description") or ""

        scraped_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

        # Parse visible services from main page (for prices/durations)
        main_services: dict[str, dict[str, Any]] = {}  # name → parsed data

        catalog_list = step_data.get("list")
        if isinstance(catalog_list, list) and len(catalog_list) > 0:
            # Salon catalog format
            for category in catalog_list:
                cat_name = str(category.get("name") or category.get("category_value") or "")
                services = category.get("services") or []
                for service in services:
                    name = service.get("name", "")
                    if name:
                        main_services[name] = {
                            "price": number_or_blank(service.get("cost", service.get("price"))),
                            "duration": number_or_blank(service.get("time")),
                            "category": cat_name,
                            "service_id": str(service.get("company_service_id") or service.get("id") or ""),
                        }
        else:
            # Master personal page: parse .service elements
            view_html = step_data.get("view", "")
            if view_html:
                view_soup = BeautifulSoup(view_html, "html.parser")
                service_els = view_soup.select(".service")
                for el in service_els:
                    svc = parse_service_from_main_element(el, url)
                    if svc["service_name"]:
                        main_services[svc["service_name"]] = svc

        logger.info("Found %s services on main page (with prices)", len(main_services))

        # === Step 2: Fetch /services page for full list with images ===
        services_url = build_services_url(url, company_id)
        all_services: list[dict[str, Any]] = []

        try:
            services_page = self._request_with_retries(services_url)
            all_services = parse_services_page(services_page.text, url)
        except Exception as exc:
            logger.warning("Could not fetch /services page: %s", exc)

        # If no services from /services page, fall back to main page services
        if not all_services:
            logger.warning("No services from /services page, using main page services only")
            all_services = [
                {"service_name": name, "image_url": "", "service_url": data.get("service_url", "")}
                for name, data in main_services.items()
            ]

        # === Step 3: Merge — services page has full data, main page as fallback ==
        categories_map: dict[str, dict[str, Any]] = {}
        parsed_services: list[ParsedService] = []

        for svc in all_services:
            name = svc["service_name"]
            main_data = main_services.get(name, {})

            # Prefer services page data, fall back to main page
            price = svc.get("price") or main_data.get("price", "")
            duration_raw = svc.get("duration_minutes") or main_data.get("duration_minutes", "")
            category = svc.get("category") or main_data.get("category", "Услуги")
            service_id = svc.get("service_id") or main_data.get("service_id", "")

            is_from = bool(re.search(r"\bот\b", str(price), re.IGNORECASE)) if isinstance(price, str) else False
            price_clean = number_or_blank(price) if price != "" else ""
            price_text = ("от " if is_from and price_clean != "" else "") + (
                f"{price_clean} RUB" if price_clean != "" else ""
            )
            # duration is already in minutes (int) from parse_service_from_main_element
            if isinstance(duration_raw, (int, float)):
                duration_minutes = int(duration_raw)
                duration_text = format_duration(duration_minutes)
            elif duration_raw != "":
                parsed_dur = parse_duration_text(str(duration_raw))
                duration_minutes = parsed_dur if isinstance(parsed_dur, (int, float)) else ""
                duration_text = format_duration(duration_minutes) if isinstance(duration_minutes, (int, float)) else str(duration_raw)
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
                    service_id=service_id,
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
