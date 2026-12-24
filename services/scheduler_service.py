"""Фоновый планировщик перепарсинга профилей дикиди.

Запускает периодическое обновление всех профилей всех пользователей
с настраиваемым интервалом. Поддерживает включение/выключение и
ручной запуск перепарсинга по кнопке.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.memory import MemoryJobStore

from database import async_session_maker, Profile, Service
from parsers.dikidi import DikidiParser
from sqlalchemy import select, delete

logger = logging.getLogger("dikidi.scheduler")


# Глобальный экземпляр планировщика
_scheduler: Optional[BackgroundScheduler] = None
# Настройки по умолчанию
DEFAULT_INTERVAL_MINUTES = 6 * 60  # 6 часов
JOB_ID = "parse_all_profiles_job"


def _run_parse_all() -> None:
    """Синхронная обёртка для запуска async парсинга всех профилей."""
    try:
        asyncio.run(_parse_all_profiles_async())
    except Exception as exc:
        logger.exception("Scheduled parse-all failed: %s", exc)


async def _parse_all_profiles_async() -> None:
    """Перепарсит все профили всех пользователей."""
    async with async_session_maker() as db:
        result = await db.execute(select(Profile))
        profiles = result.scalars().all()

        if not profiles:
            logger.info("No profiles to parse on schedule")
            return

        logger.info("Scheduled parse: %d profiles", len(profiles))

        parser = DikidiParser(timeout=30, retries=3, delay=1.0)

        for profile in profiles:
            try:
                parsed = parser.parse(profile.dikidi_url, fetch_descriptions=True)
            except Exception as exc:
                logger.exception(
                    "Failed to parse profile %s (%s): %s",
                    profile.dikidi_id,
                    profile.dikidi_url,
                    exc,
                )
                continue

            # Обновляем информацию о профиле
            profile.company_name = parsed.company_name
            profile.address = parsed.address
            profile.phone = parsed.phone
            profile.description = parsed.description
            profile.last_parsed_at = datetime.fromisoformat(parsed.scraped_at)

            # Заменяем услуги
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
            logger.info(
                "Profile %s refreshed: %d services (%d with price)",
                profile.dikidi_id,
                parsed.total_services,
                parsed.services_with_price,
            )


def start_scheduler(interval_minutes: int = DEFAULT_INTERVAL_MINUTES) -> None:
    """Запускает фоновый планировщик перепарсинга."""
    global _scheduler

    if _scheduler is not None:
        logger.warning("Scheduler already running")
        return

    _scheduler = BackgroundScheduler(jobstores={"default": MemoryJobStore()})
    _scheduler.add_job(
        _run_parse_all,
        trigger=IntervalTrigger(minutes=interval_minutes),
        id=JOB_ID,
        name="Parse all DIKIDI profiles",
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc),
    )
    _scheduler.start()
    logger.info(
        "Scheduler started: parse-all every %d minutes", interval_minutes
    )


def stop_scheduler() -> None:
    """Останавливает фоновый планировщик."""
    global _scheduler

    if _scheduler is None:
        logger.warning("Scheduler not running")
        return

    _scheduler.shutdown(wait=False)
    _scheduler = None
    logger.info("Scheduler stopped")


def get_scheduler_status() -> dict:
    """Возвращает текущий статус планировщика."""
    if _scheduler is None:
        return {"running": False, "job": None, "next_run": None}

    job = _scheduler.get_job(JOB_ID)
    if job is None:
        return {"running": True, "job": None, "next_run": None}

    return {
        "running": True,
        "job": job.id,
        "interval_seconds": job.trigger.interval.total_seconds()
        if hasattr(job.trigger, "interval")
        else None,
        "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
    }


def trigger_parse_all_now() -> None:
    """Немедленно запускает перепарсинг всех профилей (по кнопке)."""
    logger.info("Manual trigger: parse all profiles")
    _run_parse_all()


def is_running() -> bool:
    return _scheduler is not None
