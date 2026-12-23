"""Authentication routes: registration and login.

Personal data consent is mandatory per Federal Law No. 152-FZ "On Personal Data".
"""

from fastapi import APIRouter, Depends, Form, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from security import get_password_hash, create_access_token, verify_password
from database import async_session_maker, User
from models import UserCreate, UserSchema, Token

router = APIRouter(prefix="/auth", tags=["auth"])


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    user_in: UserCreate,
) -> dict:
    """Регистрация нового пользователя (отладочная версия без зависимостей)."""
    if not user_in.personal_data_consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Требуется согласие на обработку персональных данных",
        )

    async with async_session_maker() as db:
        result = await db.execute(select(User).where(User.email == user_in.email))
        existing = result.scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Пользователь с таким email уже зарегистрирован",
            )

        new_user = User(
            email=user_in.email,
            hashed_password=get_password_hash(user_in.password),
            personal_data_consent=user_in.personal_data_consent,
        )
        db.add(new_user)
        await db.commit()
        await db.refresh(new_user)

        return {"id": new_user.id, "email": new_user.email, "consent": new_user.personal_data_consent}


@router.post("/login", response_model=Token)
async def login(
    email: str = Form(...),
    password: str = Form(...),
) -> Token:
    """Получение JWT-токена после проверки email и пароля."""
    async with async_session_maker() as db:
        result = await db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Неверный email или пароль",
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Пользователь деактивирован",
            )
        if not user.personal_data_consent:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Требуется согласие на обработку персональных данных",
            )

        if not verify_password(password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Неверный email или пароль",
            )

        access_token = create_access_token(data={"sub": str(user.id)})
        return Token(access_token=access_token)
