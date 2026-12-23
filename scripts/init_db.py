"""Инициализация БД: создать пользователя id=1 и привязать к нему все 6 профилей дикиди."""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from database import async_session_maker, engine, init_db, User, Profile  # noqa: E402
from security import get_password_hash  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402


DIKIDI_PROFILES = [
    (2140910, "https://dikidi.ru/2140910"),
    (172199, "https://dikidi.ru/172199"),
    (2194094, "https://dikidi.ru/2194094"),
    (1709388, "https://dikidi.ru/1709388"),
    (1884514, "https://dikidi.ru/1884514"),
    (584993, "https://dikidi.ru/584993"),
]


async def init() -> None:
    await init_db()

    async with async_session_maker() as db:
        # Создаём пользователя id=1 (владелец существующих профилей)
        result = await db.execute(select(User).where(User.id == 1))
        admin = result.scalar_one_or_none()
        if not admin:
            admin = User(
                id=1,
                email="admin@dikidi-parser.local",
                hashed_password=get_password_hash("admin123"),
                personal_data_consent=True,
                is_active=True,
            )
            db.add(admin)
            await db.commit()
            await db.refresh(admin)
            print(f"Created admin user id={admin.id} email={admin.email}")
        else:
            print(f"Admin user already exists id={admin.id} email={admin.email}")

        # Привязываем все 6 профили к пользователю id=1 (если ещё не привязаны)
        for dikidi_id, dikidi_url in DIKIDI_PROFILES:
            result = await db.execute(
                select(Profile).where(
                    Profile.dikidi_id == dikidi_id,
                    Profile.user_id == admin.id,
                )
            )
            existing = result.scalar_one_or_none()
            if existing:
                print(f"  Profile dikidi_id={dikidi_id} already exists for user {admin.id}")
            else:
                profile = Profile(
                    dikidi_id=dikidi_id,
                    dikidi_url=dikidi_url,
                    company_name="Unknown",
                    user_id=admin.id,
                )
                db.add(profile)
                await db.commit()
                await db.refresh(profile)
                print(f"  Created profile id={profile.id} dikidi_id={dikidi_id} for user {admin.id}")


if __name__ == "__main__":
    asyncio.run(init())
