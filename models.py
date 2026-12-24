from pydantic import BaseModel, Field, EmailStr
from typing import Optional, List
from datetime import datetime


class ServiceSchema(BaseModel):
    id: Optional[int] = None
    name: str
    description: Optional[str] = ""
    price: float
    duration_minutes: Optional[int] = None
    categories: Optional[List[str]] = []
    image_url: Optional[str] = None
    service_url: Optional[str] = None  # прямая ссылка на услугу на Dikidi

    class Config:
        from_attributes = True


class ProfileSchema(BaseModel):
    id: Optional[int] = None
    user_id: Optional[int] = None
    dikidi_id: int
    dikidi_url: str
    company_name: str
    address: Optional[str] = None
    phone: Optional[str] = None
    description: Optional[str] = None
    services: List[ServiceSchema] = []
    services_count: Optional[int] = None
    last_parsed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ProfileCreate(BaseModel):
    dikidi_id: int
    dikidi_url: Optional[str] = None


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    personal_data_consent: Optional[bool] = Field(None, description="Согласие на обработку персональных данных")


class UserSchema(BaseModel):
    id: Optional[int] = None
    email: str
    personal_data_consent: bool = True
    is_active: bool = True
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    user_id: Optional[int] = None
