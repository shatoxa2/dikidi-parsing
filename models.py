from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, JSON
from sqlalchemy.orm import relationship
from datetime import datetime
from database import Base

class Profile(Base):
    __tablename__ = "profiles"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, default=1)
    
    dikidi_id = Column(Integer, unique=True, nullable=False, index=True)
    dikidi_url = Column(String, unique=True)
    
    company_name = Column(String, nullable=False)
    address = Column(String)
    phone = Column(String)
    description = Column(Text)
    
    last_parsed_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    services = relationship("Service", back_populates="profile", cascade="all, delete-orphan")

class Service(Base):
    __tablename__ = "services"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    profile_id = Column(Integer, ForeignKey("profiles.id"), nullable=False)
    
    name = Column(String, nullable=False)
    description = Column(Text)
    price = Column(Float, nullable=False)
    duration_minutes = Column(Integer)
    
    categories = Column(JSON)
    image_url = Column(String)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    
    profile = relationship("Profile", back_populates="services")