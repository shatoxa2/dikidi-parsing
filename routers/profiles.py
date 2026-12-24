from fastapi import APIRouter, HTTPException, Depends, Response, status, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, update, func
from database import Profile, Service, ParseQueue, async_session_maker
from models import ProfileSchema, ProfileCreate, ServiceSchema
from parsers.dikidi import DikidiParser, ParsedProfile, ParsedService
from exporters.yml import generate_yml
from exporters.xlsx import generate_xlsx, generate_xlsx_filename
from security import get_session, get_current_user
from datetime import datetime
import logging
import os
import time
import asyncio
from typing import Annotated, Dict, List

logger = logging.getLogger("dikidi.api")

router = APIRouter()

# --- Rate limiting для публичных скачиваний (Yandex/2GIS) ---
RATE_LIMIT_MAX = 20          # запросов
RATE_LIMIT_WINDOW = 60       # секунды (1 minuta)
_rate_store: Dict[str, List[float]] = {}


def _client_ip(request: Request) -> str:
    """Получить реальный IP клиента (учитываем nginx reverse proxy)."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(ip: str) -> bool:
    """Вернуть True если запрос проходит лимит, False если превышен."""
    now = time.time()
    window_start = now - RATE_LIMIT_WINDOW

    # Очищаем старые записи
    timestamps = _rate_store.get(ip, [])
    timestamps = [t for t in timestamps if t > window_start]

    if len(timestamps) >= RATE_LIMIT_MAX:
        _rate_store[ip] = timestamps
        return False

    timestamps.append(now)
    _rate_store[ip] = timestamps
    return True


async def rate_limit_dependency(request: Request):
    """Dependency для ограничения частоты запросов на публичные скачивания."""
    ip = _client_ip(request)
    if not _check_rate_limit(ip):
        raise HTTPException(
            status_code=429,
            detail="Слишком много запросов. Попробуйте позже.",
            headers={"Retry-After": str(RATE_LIMIT_WINDOW)},
        )

# Корневая папка для хранения выгруженных файлов (Вариант А: файлы на профиль)
FILES_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files")
os.makedirs(FILES_ROOT, exist_ok=True)


def profile_files_dir(user_id: int, profile_id: int) -> str:
    """Возвращает путь к папке с файлами профиля: files/{user_id}/{profile_id}/"""
    d = os.path.join(FILES_ROOT, str(user_id), str(profile_id))
    os.makedirs(d, exist_ok=True)
    return d


def save_profile_files(
    user_id: int,
    profile_id: int,
    yml_content: str,
    xlsx_content: bytes,
) -> dict[str, str]:
    """Сохраняет YML и XLSX файлы на диск в папку профиля.

    Возвращает словарь с абсолютными путями к файлам.
    """
    d = profile_files_dir(user_id, profile_id)
    yml_path = os.path.join(d, "price.yml")
    xlsx_path = os.path.join(d, "price.xlsx")

    with open(yml_path, "w", encoding="utf-8") as f:
        f.write(yml_content)
    with open(xlsx_path, "wb") as f:
        f.write(xlsx_content)

    return {"yml": yml_path, "xlsx": xlsx_path}


@router.post(
    "/profiles",
    response_model=ProfileSchema,
    status_code=status.HTTP_201_CREATED,
)
async def create_profile(
    dikidi_id: int,
    dikidi_url: str | None = None,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
) -> ProfileSchema:
    """Создать профиль клиента на базе ссылки dikidi.

    Профиль привязывается к текущему authenticated пользователю
    (изоляция рабочих пространств).
    """
    existing = await db.execute(
        select(Profile).where(
            Profile.dikidi_id == dikidi_id,
            Profile.user_id == current_user.id,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Profile already exists")

    url = dikidi_url or f"https://dikidi.ru/{dikidi_id}"

    new_profile = Profile(
        dikidi_id=dikidi_id,
        dikidi_url=url,
        company_name="Unknown",
        user_id=current_user.id,
    )

    db.add(new_profile)
    await db.commit()
    await db.refresh(new_profile)

    return {
        "id": new_profile.id,
        "dikidi_id": new_profile.dikidi_id,
        "dikidi_url": new_profile.dikidi_url,
        "company_name": new_profile.company_name,
        "address": new_profile.address,
        "phone": new_profile.phone,
        "description": new_profile.description,
        "last_parsed_at": new_profile.last_parsed_at,
        "created_at": new_profile.created_at,
        "services": [],
    }


@router.get("/profiles", response_model=list[ProfileSchema])
async def list_profiles(
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
) -> list[ProfileSchema]:
    """Список профилей текущего пользователя (изоляция рабочих пространств)."""
    result = await db.execute(
        select(Profile).where(Profile.user_id == current_user.id)
    )
    profiles = result.scalars().all()

    # Подсчитываем услуги для каждого профиля (без загрузки самих услуг — лёгкий COUNT)
    from sqlalchemy import func
    profile_ids = [p.id for p in profiles]
    services_count_map = {}
    if profile_ids:
        sc_result = await db.execute(
            select(Service.profile_id, func.count(Service.id))
            .where(Service.profile_id.in_(profile_ids))
            .group_by(Service.profile_id)
        )
        for pid, cnt in sc_result.all():
            services_count_map[pid] = cnt

    return [
        {
            "id": p.id,
            "dikidi_id": p.dikidi_id,
            "dikidi_url": p.dikidi_url,
            "company_name": p.company_name,
            "address": p.address,
            "phone": p.phone,
            "description": p.description,
            "last_parsed_at": p.last_parsed_at,
            "created_at": p.created_at,
            "services_count": services_count_map.get(p.id, 0),
        }
        for p in profiles
    ]


@router.get("/profiles/{profile_id}", response_model=ProfileSchema)
async def get_profile(
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
) -> ProfileSchema:
    """Получить профиль по ID с услугами (только свои профили)."""
    result = await db.execute(
        select(Profile).where(Profile.id == profile_id, Profile.user_id == current_user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    result_services = await db.execute(
        select(Service).where(Service.profile_id == profile_id)
    )
    services = result_services.scalars().all()

    return {
        "id": profile.id,
        "dikidi_id": profile.dikidi_id,
        "dikidi_url": profile.dikidi_url,
        "company_name": profile.company_name,
        "address": profile.address,
        "phone": profile.phone,
        "description": profile.description,
        "last_parsed_at": profile.last_parsed_at,
        "created_at": profile.created_at,
        "services": [
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "price": s.price,
                "duration_minutes": s.duration_minutes,
                "categories": s.categories or [],
                "image_url": s.image_url,
                "service_url": s.service_url,
                "created_at": s.created_at,
            }
            for s in services
        ],
    }


@router.post("/profiles/{profile_id}/parse")
async def parse_profile(
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
):
    """Запустить парсинг публичной страницы Dikidi и сохранить результаты в БД.

    Доступно только владельцу профиля.
    """
    result = await db.execute(
        select(Profile).where(Profile.id == profile_id, Profile.user_id == current_user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    parser = DikidiParser()
    try:
        parsed = parser.parse(profile.dikidi_url, fetch_descriptions=True)
    except Exception as exc:
        logger.exception("Parsing failed for profile %s", profile_id)
        raise HTTPException(status_code=500, detail=f"Parsing failed: {str(exc)}")

    # Update profile info
    profile.company_name = parsed.company_name
    profile.last_parsed_at = datetime.fromisoformat(parsed.scraped_at)

    # Remove old services
    await db.execute(delete(Service).where(Service.profile_id == profile_id))

    # Add new services
    for svc in parsed.services:
        price_val = svc.price if svc.price not in ("", None) else 0.0
        duration_val = None
        if svc.duration_minutes not in ("", None):
            try:
                duration_val = int(svc.duration_minutes)
            except (ValueError, TypeError):
                duration_val = None

        new_service = Service(
            profile_id=profile.id,
            name=svc.service_name,
            description=svc.description,
            price=float(price_val),
            duration_minutes=duration_val,
            categories=[svc.category] if svc.category else [],
            image_url=svc.image_url,
            service_url=svc.service_url,
        )
        db.add(new_service)

    await db.commit()
    await db.refresh(profile)

    # Сохраняем YML и XLSX файлы на диск (Вариант А)
    yml_content = generate_yml(parsed)
    xlsx_content = generate_xlsx(parsed)
    saved = save_profile_files(profile.user_id, profile.id, yml_content, xlsx_content)

    return {
        "message": "Parsing completed",
        "profile_id": profile.id,
        "total_services": parsed.total_services,
        "services_with_price": parsed.services_with_price,
        "categories": len(parsed.categories),
        "files": {
            "yml_url": f"/api/v1/profiles/{profile.id}/download/yml",
            "xlsx_url": f"/api/v1/profiles/{profile.id}/download/xlsx",
        },
    }


@router.get("/profiles/{profile_id}/download/yml")
@router.get("/profiles/{profile_id}/yml")
async def get_yml(
    request: Request,
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    _: None = Depends(rate_limit_dependency),
):
    """Отдать сохранённый YML-файл (публичная ссылка для Яндекс Карт, 2GIS)."""
    result = await db.execute(
        select(Profile).where(Profile.id == profile_id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    yml_path = os.path.join(profile_files_dir(profile.user_id, profile_id), "price.yml")
    if not os.path.exists(yml_path):
        raise HTTPException(status_code=404, detail="YML file not found. Run parsing first.")

    return FileResponse(
        path=yml_path,
        media_type="application/xml",
        filename=f"dikidi_{profile.dikidi_id}.yml",
    )


@router.get("/profiles/{profile_id}/download/xlsx")
async def get_xlsx(
    request: Request,
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    _: None = Depends(rate_limit_dependency),
):
    """Отдать сохранённый XLSX-файл (публичная ссылка)."""
    result = await db.execute(
        select(Profile).where(Profile.id == profile_id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    xlsx_path = os.path.join(profile_files_dir(profile.user_id, profile_id), "price.xlsx")
    if not os.path.exists(xlsx_path):
        raise HTTPException(status_code=404, detail="XLSX file not found. Run parsing first.")

    return FileResponse(
        path=xlsx_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=f"dikidi_{profile.dikidi_id}.xlsx",
    )


@router.get("/profiles/{profile_id}/files")
async def get_profile_files(
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
):
    """Вернуть информацию о доступных файлах профиля (YML, XLSX) и ссылки на них."""
    result = await db.execute(
        select(Profile).where(Profile.id == profile_id, Profile.user_id == current_user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    d = profile_files_dir(profile.user_id, profile_id)
    yml_path = os.path.join(d, "price.yml")
    xlsx_path = os.path.join(d, "price.xlsx")

    return {
        "profile_id": profile.id,
        "dikidi_id": profile.dikidi_id,
        "files": {
            "yml": {
                "exists": os.path.exists(yml_path),
                "url": f"/api/v1/profiles/{profile.id}/download/yml",
            },
            "xlsx": {
                "exists": os.path.exists(xlsx_path),
                "url": f"/api/v1/profiles/{profile.id}/download/xlsx",
            },
        },
    }


@router.delete("/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_profile(
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
):
    """Удалить профиль пользователя (только свой)."""
    result = await db.execute(
        select(Profile).where(Profile.id == profile_id, Profile.user_id == current_user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    await db.delete(profile)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _parse_user_profiles(
    db: AsyncSession,
    user_id: int,
    parser: DikidiParser,
) -> dict:
    """Выполнить парсинг всех профилей пользователя. Возвращает статистику."""
    result = await db.execute(
        select(Profile).where(Profile.user_id == user_id)
    )
    profiles = result.scalars().all()

    if not profiles:
        return {"message": "No profiles found", "results": []}

    results = []

    for profile in profiles:
        try:
            parsed = await asyncio.to_thread(
                parser.parse, profile.dikidi_url, True
            )
        except Exception as exc:
            logger.exception("Failed to parse profile %s", profile.dikidi_id)
            results.append({
                "profile_id": profile.id,
                "dikidi_id": profile.dikidi_id,
                "status": "error",
                "error": str(exc),
            })
            continue

        profile.company_name = parsed.company_name
        profile.address = parsed.address
        profile.phone = parsed.phone
        profile.description = parsed.description
        profile.last_parsed_at = datetime.fromisoformat(parsed.scraped_at)

        await db.execute(delete(Service).where(Service.profile_id == profile.id))

        for svc in parsed.services:
            price_val = svc.price if svc.price not in ("", None) else 0.0
            try:
                price_val = float(price_val)
            except (ValueError, TypeError):
                price_val = 0.0

            duration_val = None
            if svc.duration_minutes not in ("", None):
                try:
                    duration_val = int(svc.duration_minutes)
                except (ValueError, TypeError):
                    duration_val = None

            new_service = Service(
                profile_id=profile.id,
                name=svc.service_name,
                description=svc.description,
                price=price_val,
                duration_minutes=duration_val,
                categories=[svc.category] if svc.category else [],
                image_url=svc.image_url,
                service_url=svc.service_url,
            )
            db.add(new_service)

        await db.commit()

        yml_content = generate_yml(parsed)
        xlsx_content = generate_xlsx(parsed)
        save_profile_files(profile.user_id, profile.id, yml_content, xlsx_content)

        results.append({
            "profile_id": profile.id,
            "dikidi_id": profile.dikidi_id,
            "company_name": parsed.company_name,
            "status": "ok",
            "total_services": parsed.total_services,
            "services_with_price": parsed.services_with_price,
            "categories": len(parsed.categories),
        })

    return {
        "message": f"Parsed {len(results)} profile(s)",
        "results": results,
    }


@router.get("/profiles/queue-status")
async def get_queue_status(
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
):
    """Получить текущий статус очереди парсинга без создания новой записи."""
    user_id = current_user.id

    active = await db.execute(
        select(ParseQueue).where(
            ParseQueue.user_id == user_id,
            ParseQueue.status == "active",
        )
    )
    active_entry = active.scalar_one_or_none()

    queued = await db.execute(
        select(ParseQueue).where(
            ParseQueue.user_id == user_id,
            ParseQueue.status == "queued",
        ).order_by(ParseQueue.created_at.asc())
    )
    queued_entries = queued.scalars().all()

    if not active_entry and not queued_entries:
        return {"status": "idle", "active": False, "queued_count": 0, "position": None}

    # Считаем позицию первой queued записи
    position = None
    if queued_entries:
        first = queued_entries[0]
        pos = await db.execute(
            select(func.count(ParseQueue.id)).where(
                ParseQueue.user_id == user_id,
                ParseQueue.status == "queued",
                ParseQueue.id <= first.id,
            )
        )
        position = pos.scalar_one()

    return {
        "status": "active" if active_entry else "queued",
        "active": active_entry is not None,
        "queued_count": len(queued_entries),
        "position": position,
        "detail": "Парсинг выполняется" if active_entry else f"Вы в очереди. Позиция: {position}",
    }


@router.post("/profiles/parse-all")
async def parse_all_profiles(
    db: Annotated[AsyncSession, Depends(get_session)] = None,
    current_user: Annotated[object, Depends(get_current_user)] = None,
):
    """Запустить парсинг всех профилей текущего пользователя (по кнопке).

    Возвращает статистику по каждому профилю.
    Если парсинг уже выполняется — запрос встаёт в очередь и выполнится автоматически
    после завершения текущего.
    """
    user_id = current_user.id

    # Проверяем, есть ли активный парсинг для этого пользователя
    active = await db.execute(
        select(ParseQueue).where(
            ParseQueue.user_id == user_id,
            ParseQueue.status == "active",
        )
    )
    if active.scalar_one_or_none():
        # Есть активный парсинг — встаём в очередь
        queued = ParseQueue(user_id=user_id, status="queued")
        db.add(queued)
        await db.commit()
        await db.refresh(queued)

        # Считаем позицию в очереди
        position = await db.execute(
            select(func.count(ParseQueue.id)).where(
                ParseQueue.user_id == user_id,
                ParseQueue.status == "queued",
                ParseQueue.id <= queued.id,
            )
        )
        pos = position.scalar_one()

        return JSONResponse(
            status_code=202,
            content={
                "status": "queued",
                "message": "Парсинг уже выполняется. Вы в очереди.",
                "position": pos,
                "detail": f"Ваш запрос поставлен в очередь. Позиция: {pos}. "
                f"Запустится автоматически после завершения текущего парсинга.",
            },
        )

    # Нет активного парсинга — начинаем сейчас
    queue_entry = ParseQueue(user_id=user_id, status="active", started_at=datetime.utcnow())
    db.add(queue_entry)
    await db.commit()
    await db.refresh(queue_entry)

    parser = DikidiParser(timeout=30, retries=3, delay=1.0)
    try:
        result = await _parse_user_profiles(db, user_id, parser)
        return result
    finally:
        # Помечаем текущий как завершённый
        await db.execute(
            update(ParseQueue)
            .where(ParseQueue.id == queue_entry.id)
            .values(status="completed", completed_at=datetime.utcnow())
        )
        await db.commit()

        # Если есть ожидающие в очереди — запускаем следующий
        next_queued = await db.execute(
            select(ParseQueue).where(
                ParseQueue.user_id == user_id,
                ParseQueue.status == "queued",
            ).order_by(ParseQueue.created_at.asc()).limit(1)
        )
        next_entry = next_queued.scalar_one_or_none()
        if next_entry:
            asyncio.create_task(_run_queued_parse(current_user))


async def _run_queued_parse(current_user: object):
    """Запустить отложенный парсинг из очереди (фоновая задача)."""
    user_id = current_user.id

    async with async_session_maker() as db:
        # Помечаем следующий как активный
        next_entry = await db.execute(
            select(ParseQueue).where(
                ParseQueue.user_id == user_id,
                ParseQueue.status == "queued",
            ).order_by(ParseQueue.created_at.asc()).limit(1)
        )
        entry = next_entry.scalar_one_or_none()
        if not entry:
            return

        await db.execute(
            update(ParseQueue)
            .where(ParseQueue.id == entry.id)
            .values(status="active", started_at=datetime.utcnow())
        )
        await db.commit()

        parser = DikidiParser(timeout=30, retries=3, delay=1.0)
        try:
            await _parse_user_profiles(db, user_id, parser)
        finally:
            await db.execute(
                update(ParseQueue)
                .where(ParseQueue.id == entry.id)
                .values(status="completed", completed_at=datetime.utcnow())
            )
            await db.commit()

            # Проверяем, есть ли ещё в очереди
            another = await db.execute(
                select(ParseQueue).where(
                    ParseQueue.user_id == user_id,
                    ParseQueue.status == "queued",
                ).order_by(ParseQueue.created_at.asc()).limit(1)
            )
            if another.scalar_one_or_none():
                asyncio.create_task(_run_queued_parse(current_user))
