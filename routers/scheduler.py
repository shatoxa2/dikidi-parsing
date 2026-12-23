"""Управление фоновым планировщиком перепарсинга."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status

from security import get_session, get_current_user
from services import scheduler_service
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/scheduler", tags=["scheduler"])


@router.get("/status")
async def scheduler_status() -> dict:
    """Текущий статус планировщика (запущен/остановлен, следующий запуск)."""
    return scheduler_service.get_scheduler_status()


@router.post("/start")
async def scheduler_start(
    interval_minutes: Optional[int] = None,
) -> dict:
    """Запустить фоновое перепарсинг по расписанию.

    Args:
        interval_minutes: интервал в минутах (по умолчанию 360 = 6 часов)
    """
    if scheduler_service.is_running():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Scheduler already running",
        )

    interval = interval_minutes or 6 * 60
    if interval < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Interval must be at least 5 minutes",
        )

    scheduler_service.start_scheduler(interval_minutes=interval)
    return {
        "message": "Scheduler started",
        "interval_minutes": interval,
    }


@router.post("/stop")
async def scheduler_stop() -> dict:
    """Остановить фоновое перепарсинг."""
    if not scheduler_service.is_running():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Scheduler not running",
        )

    scheduler_service.stop_scheduler()
    return {"message": "Scheduler stopped"}


@router.post("/run-now")
async def scheduler_run_now() -> dict:
    """Немедленно запустить перепарсинг всех профилей (по кнопке)."""
    scheduler_service.trigger_parse_all_now()
    return {"message": "Parse-all triggered"}
