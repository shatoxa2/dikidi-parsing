"""YML (Yandex Market Language) export for parsed Dikidi profiles.

Generates XML compatible with Yandex Business / Yandex Maps service import.
"""

from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement, ElementTree, tostring
from xml.dom import minidom
from datetime import datetime, timezone

from parsers.dikidi import ParsedProfile


def _yml_date() -> str:
    """Дата генерации в формате YYYY-MM-DD hh:mm (требование Яндекса)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


def generate_yml(profile: ParsedProfile, currency: str = "RUR") -> str:
    """Generate YML XML string for a parsed profile.

    Structure follows Yandex Market Language for services:
    yml_catalog -> shop -> (company, currencies, categories, offers)
    """
    root = Element("yml_catalog", {"date": _yml_date()})
    shop = SubElement(root, "shop")

    # Shop basic info
    name = SubElement(shop, "name")
    name.text = profile.company_name

    company = SubElement(shop, "company")
    company.text = profile.company_name

    if profile.phone:
        phone_el = SubElement(shop, "phone")
        phone_el.text = profile.phone

    # URL магазина (обязательно для Яндекс Маркета/Бизнеса)
    url_el = SubElement(shop, "url")
    url_el.text = profile.dikidi_url

    # Currencies
    currencies = SubElement(shop, "currencies")
    currency_el = SubElement(currencies, "currency", {"id": currency, "rate": "1"})

    # Categories
    shop_categories = SubElement(shop, "categories")
    seen_category_ids: set[str] = set()
    for cat in profile.categories:
        cat_id = str(cat.get("category_id", "")) or cat.get("category", "")
        if cat_id and cat_id not in seen_category_ids:
            seen_category_ids.add(cat_id)
            cat_el = SubElement(shop_categories, "category", {"id": cat_id})
            cat_el.text = cat.get("category", "Услуги")

    # Построим карту category_id -> category name для валидации
    category_id_to_name: dict[str, str] = {}
    for cat in profile.categories:
        cid = str(cat.get("category_id", ""))
        cname = cat.get("category", "")
        if cid:
            category_id_to_name[cid] = cname

    # Категория по умолчанию, если у услуги нет категории
    DEFAULT_CATEGORY_ID = "1"
    DEFAULT_CATEGORY_NAME = "Услуги"

    # Offers (services)
    offers = SubElement(shop, "offers")

    for idx, service in enumerate(profile.services):
        offer_id = str(service.service_id or idx)
        offer = SubElement(offers, "offer", {"id": offer_id, "available": "true"})

        # Name (required)
        offer_name = SubElement(offer, "name")
        offer_name.text = service.service_name or "Услуга без названия"

        # CategoryId — обязательное поле для Яндекс
        cat_id = service.category_id or DEFAULT_CATEGORY_ID
        offer_cat = SubElement(offer, "categoryId")
        offer_cat.text = str(cat_id)

        # Если категория не найдена в списке — добавим её автоматически
        if cat_id not in category_id_to_name:
            cat_el = SubElement(shop_categories, "category", {"id": cat_id})
            cat_el.text = service.category or DEFAULT_CATEGORY_NAME
            category_id_to_name[cat_id] = service.category or DEFAULT_CATEGORY_NAME

        # Vendor (производитель/бренд) — обязателен для Яндекс Бизнес и vendor.model
        vendor = SubElement(offer, "vendor")
        vendor.text = profile.company_name or "Dikidi"

        # Price
        price_el = SubElement(offer, "price")
        price_el.text = str(service.price) if service.price != "" else "0"

        # Currency
        currency_el = SubElement(offer, "currencyId")
        currency_el.text = currency

        # Description
        description = SubElement(offer, "description")
        description.text = service.description or service.service_name or ""

        # Duration as param
        if service.duration_minutes and service.duration_minutes != "":
            param = SubElement(offer, "param", {"name": "Время выполнения", "unit": "минуты"})
            param.text = str(service.duration_minutes)

        # Staff as param
        if service.staff_or_specialist:
            param_staff = SubElement(offer, "param", {"name": "Специалист"})
            param_staff.text = service.staff_or_specialist

        # Picture (if available — not all services have images)
        if service.image_url:
            picture = SubElement(offer, "picture")
            picture.text = service.image_url

        # Service URL (прямая ссылка на услугу для Яндекс Карт / 2GIS)
        if service.service_url:
            url_el = SubElement(offer, "url")
            url_el.text = service.service_url

    # Convert to pretty-printed XML string
    rough_string = tostring(root, encoding="unicode")
    reparsed = minidom.parseString(rough_string)
    return reparsed.toprettyxml(indent="  ", encoding="utf-8").decode("utf-8")