from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from database import get_session
from models import Profile, Service
from config import get_settings

router = APIRouter()

# Pydantic схема для профиля (выходная)
class ProfileOut:
    def __init__(self, id, dikidi_id, dikidi_url, company_name, address, phone, description, last_parsed_at, created_at, services=None):
        self.id = id
        self.dikidi_id = dikidi_id
        self.dikidi_url = dikidi_url
        self.company_name = company_name
        self.address = address
        self.phone = phone
        self.description = description
        self.last_parsed_at = last_parsed_at
        self.created_at = created_at
        self.services = services or []

class ServiceOut:
    def __init__(self, id, name, description, price, duration_minutes, categories, image_url, created_at):
        self.id = id
        self.name = name
        self.description = description
        self.price = price
        self.duration_minutes = duration_minutes
        self.categories = categories or []
        self.image_url = image_url
        self.created_at = created_at

# Схема для создания профиля (входная)
class ProfileCreate:
    def __init__(self, dikidi_id: int, dikidi_url: str = None):
        self.dikidi_id = dikidi_id
        self.dikidi_url = dikidi_url

@router.post("/profiles")
async def create_profile(dikidi_id: int, dikidi_url: str = None, db: AsyncSession = Depends(get_session)):
    """Создать профиль клиента на базе ссылки dikidi"""
    # Проверяем, существует ли уже такой профиль
    existing = await db.execute(select(Profile).where(Profile.dikidi_id == dikidi_id))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Profile already exists")
    
    url = dikidi_url or f"https://dikidi.ru/{dikidi_id}"
    
    new_profile = Profile(
        dikidi_id=dikidi_id,
        dikidi_url=url,
        company_name="Unknown",
        user_id=1
    )
    
    db.add(new_profile)
    await db.commit()
    await db.refresh(new_profile)
    
    return new_profile

@router.get("/profiles/{profile_id}")
async def get_profile(profile_id: int, db: AsyncSession = Depends(get_session)):
    """Получить профиль по ID"""
    result = await db.execute(select(Profile).where(Profile.id == profile_id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    
    # Загружаем услуги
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
                "categories": s.categories,
                "image_url": s.image_url,
                "created_at": s.created_at
            }
            for s in services
        ]
    }