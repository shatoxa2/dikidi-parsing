"""Refresh all DIKIDI profiles in the local database.

Usage:
    .venv/Scripts/python.exe scripts/refresh_all_profiles.py
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime

sys.path.insert(0, ".")

from database import async_session_maker as AsyncSessionLocal, engine, init_db  # noqa: E402
from sqlalchemy import select, delete  # noqa: E402
from database import Profile, Service  # noqa: E402
from parsers.dikidi import DikidiParser  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("refresh_profiles")


async def refresh_all() -> None:
    await init_db()
    parser = DikidiParser(timeout=30, retries=3, delay=1.0)

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Profile))
        profiles = result.scalars().all()

        if not profiles:
            logger.warning("No profiles found in database. Create profiles first via POST /api/v1/profiles")
            return

        logger.info("Found %d profiles to refresh", len(profiles))

        for profile in profiles:
            logger.info("Refreshing profile %s (%s)", profile.dikidi_id, profile.dikidi_url)
            try:
                parsed = parser.parse(profile.dikidi_url, fetch_descriptions=False)
            except Exception as exc:
                logger.exception("Failed to parse profile %s: %s", profile.dikidi_id, exc)
                continue

            # Update profile fields
            profile.company_name = parsed.company_name
            profile.address = parsed.address
            profile.phone = parsed.phone
            profile.description = parsed.description
            profile.last_parsed_at = datetime.fromisoformat(parsed.scraped_at)

            # Replace services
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
                )
                db.add(new_service)

            await db.commit()
            logger.info(
                "Profile %s refreshed: %d services (%d with price), %d categories",
                profile.dikidi_id,
                parsed.total_services,
                parsed.services_with_price,
                len(parsed.categories),
            )


if __name__ == "__main__":
    asyncio.run(refresh_all())
