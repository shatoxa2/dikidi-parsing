from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, JSON, Boolean, UniqueConstraint
from datetime import datetime

DATABASE_URL = "sqlite+aiosqlite:///./dikidi.db"

engine = create_async_engine(DATABASE_URL, echo=False)
async_session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String, unique=True, nullable=False, index=True)
    hashed_password = Column(String, nullable=False)
    personal_data_consent = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    profiles = relationship("Profile", back_populates="user", cascade="all, delete-orphan")


class Profile(Base):
    __tablename__ = "profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    dikidi_id = Column(Integer, nullable=False, index=True)
    dikidi_url = Column(String, nullable=False)

    company_name = Column(String, nullable=False)
    address = Column(String)
    phone = Column(String)
    description = Column(Text)

    last_parsed_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="profiles")
    services = relationship("Service", back_populates="profile", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("user_id", "dikidi_id", name="uq_profile_user_dikidi_id"),
        UniqueConstraint("user_id", "dikidi_url", name="uq_profile_user_dikidi_url"),
    )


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
    service_url = Column(String)  # прямая ссылка на услугу на Dikidi (для Яндекс/2GIS)

    created_at = Column(DateTime, default=datetime.utcnow)

    profile = relationship("Profile", back_populates="services")


class ParseQueue(Base):
    """Очередь парсинга на пользователя — хранится в БД для выживаемости после перезапуска."""
    __tablename__ = "parse_queue"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(String, nullable=False, default="queued")  # queued, active, completed, failed
    created_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # При запуске сбрасываем активные парсинги (сервер перезапустился — они прерваны)
    async with async_session_maker() as session:
        from sqlalchemy import update
        await session.execute(
            update(ParseQueue).where(ParseQueue.status == "active").values(status="failed")
        )
        await session.commit()


async def get_session() -> AsyncSession:
    async with async_session_maker() as session:
        yield session
