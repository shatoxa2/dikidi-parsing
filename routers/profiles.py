from fastapi import APIRouter, HTTPException, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from database import get_session, Profile, Service
from models import ProfileSchema, ProfileCreate, ServiceSchema
from config import get_settings
from parsers.dikidi import DikidiParser
from exporters.yml import generate_yml
from datetime import datetime
import logging

logger = logging.getLogger("dikidi.api")

router = APIRouter()


@router.post("/profiles", response_model=ProfileSchema)
async def create_profile(dikidi_id: int, dikidi_url: str = None, db: AsyncSession = Depends(get_session)):
    """Создать профиль клиента на базе ссылки dikidi"""
    existing = await db.execute(select(Profile).where(Profile.dikidi_id == dikidi_id))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Profile already exists")

    url = dikidi_url or f"https://dikidi.ru/{dikidi_id}"

    new_profile = Profile(
        dikidi_id=dikidi_id,
        dikidi_url=url,
        company_name="Unknown",
        user_id=1,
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


@router.get("/profiles/{profile_id}", response_model=ProfileSchema)
async def get_profile(profile_id: int, db: AsyncSession = Depends(get_session)):
    """Получить профиль по ID с услугами"""
    result = await db.execute(select(Profile).where(Profile.id == profile_id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    result_services = await db.execute(select(Service).where(Service.profile_id == profile_id))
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
                "created_at": s.created_at,
            }
            for s in services
        ],
    }


@router.post("/profiles/{profile_id}/parse")
async def parse_profile(
    profile_id: int,
    db: AsyncSession = Depends(get_session),
):
    """Запустить парсинг публичной страницы Dikidi и сохранить результаты в БД"""
    result = await db.execute(select(Profile).where(Profile.id == profile_id))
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
        )
        db.add(new_service)

    await db.commit()
    await db.refresh(profile)

    return {
        "message": "Parsing completed",
        "profile_id": profile.id,
        "total_services": parsed.total_services,
        "services_with_price": parsed.services_with_price,
        "categories": len(parsed.categories),
    }


@router.get("/profiles/{profile_id}/yml")
async def get_yml(profile_id: int, db: AsyncSession = Depends(get_session)):
    """Скачать YML-файл для Яндекс Карт"""
    result = await db.execute(select(Profile).where(Profile.id == profile_id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    result_services = await db.execute(select(Service).where(Service.profile_id == profile_id))
    services = result_services.scalars().all()

    if not services:
        raise HTTPException(status_code=400, detail="No services found. Run parsing first.")

    # Build categories from services
    seen_cats = set()
    categories = []
    category_to_id = {}
    for s in services:
        cat = (s.categories[0] if s.categories else "")
        if cat and cat not in seen_cats:
            seen_cats.add(cat)
            cat_id = str(len(categories) + 1)
            categories.append({"category": cat, "category_id": cat_id})
            category_to_id[cat] = cat_id

    # Build ParsedProfile-like object for YML generator
    from parsers.dikidi import ParsedProfile, ParsedService

    parsed_services = []
    for s in services:
        cat_name = (s.categories[0] if s.categories else "")
        parsed_services.append(
            ParsedService(
                service_id=str(s.id),
                service_name=s.name,
                category=cat_name,
                category_id=category_to_id.get(cat_name, ""),
                subcategory="",
                category_path=cat_name,
                price=s.price,
                price_min="",
                price_max="",
                price_text=f"{s.price} RUB" if s.price else "",
                currency="RUB",
                duration_minutes=s.duration_minutes or "",
                duration_text=f"{s.duration_minutes} мин" if s.duration_minutes else "",
                description=s.description or "",
                service_url="",
                image_url=s.image_url or "",
                staff_or_specialist="",
                variants="",
                booking_available="yes",
                source_url=profile.dikidi_url,
                scraped_at=profile.last_parsed_at.isoformat() if profile.last_parsed_at else "",
                extraction_status="ok",
                extraction_notes="",
            )
        )

    yml_profile = ParsedProfile(
        dikidi_id=str(profile.dikidi_id),
        dikidi_url=profile.dikidi_url,
        company_name=profile.company_name,
        address=profile.address,
        phone=profile.phone,
        description=profile.description,
        categories=categories,
        services=parsed_services,
        scraped_at=profile.last_parsed_at or "",
        total_services=len(parsed_services),
        services_with_price=sum(1 for s in services if s.price > 0),
    )

    yml_content = generate_yml(yml_profile)

    return Response(
        content=yml_content,
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="dikidi_{profile.dikidi_id}.yml"'
        },
    )