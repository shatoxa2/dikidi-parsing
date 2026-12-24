"""Excel (.xlsx) export for parsed Dikidi profiles.

Generates a spreadsheet with service catalog data suitable for
Yandex Business, 2GIS and other platforms that accept XLSX price lists.
"""

from __future__ import annotations

from io import BytesIO
from datetime import datetime, timezone

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

from parsers.dikidi import ParsedProfile


def generate_xlsx(profile: ParsedProfile) -> bytes:
    """Generate XLSX bytes for a parsed profile.

    Columns:
    - Услуга (service name)
    - Категория
    - Цена (RUB)
    - Длительность (мин)
    - Описание
    - Картинка (URL)
    - Есть в наличии
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Услуги"

    # Styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="4A5568")
    header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Header row
    headers = [
        "Услуга",
        "Категория",
        "Цена (₽)",
        "Длительность (мин)",
        "Описание",
        "Картинка",
        "Ссылка на услугу",
        "В наличии",
    ]
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    # Data rows
    for service in profile.services:
        price = service.price if service.price != "" else 0
        duration = service.duration_minutes if service.duration_minutes != "" else ""
        ws.append([
            service.service_name or "Услуга без названия",
            service.category or "",
            price,
            duration,
            service.description or "",
            service.image_url or "",
            service.service_url or "",
            service.booking_available or "yes",
        ])

    # Auto-width columns
    for col_idx, column_cells in enumerate(ws.columns, start=1):
        max_len = 0
        column_letter = get_column_letter(col_idx)
        for cell in column_cells:
            try:
                val = str(cell.value) if cell.value is not None else ""
                max_len = max(max_len, len(val))
            except Exception:
                pass
        ws.column_dimensions[column_letter].width = min(max(max_len + 2, 10), 60)

    # Freeze header row
    ws.freeze_panes = "A2"

    # Save to bytes
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def generate_xlsx_filename(dikidi_id: str) -> str:
    """Return the XLSX filename for a profile."""
    return f"dikidi_{dikidi_id}.xlsx"
