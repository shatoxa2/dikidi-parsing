from pydantic import BaseModel, Field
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
    last_parsed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ProfileCreate(BaseModel):
    dikidi_id: int
    dikidi_url: Optional[str] = None