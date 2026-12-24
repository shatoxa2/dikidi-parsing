from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pathlib import Path
from database import init_db
from services import scheduler_service

app = FastAPI(title="Dikidi Parser API")


@app.on_event("startup")
async def startup_event():
    await init_db()
    # Запускаем фоновый планировщик перепарсинга (раз в 6 часов по умолчанию)
    scheduler_service.start_scheduler(interval_minutes=6 * 60)


@app.on_event("shutdown")
async def shutdown_event():
    scheduler_service.stop_scheduler()


@app.get("/", include_in_schema=False)
async def root():
    html_path = Path(__file__).parent / "static_welcome.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@app.get("/register", include_in_schema=False)
async def register_page():
    html_path = Path(__file__).parent / "static_register.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@app.get("/login", include_in_schema=False)
async def login_page():
    html_path = Path(__file__).parent / "static_login.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@app.get("/profiles", include_in_schema=False)
async def profiles_page():
    html_path = Path(__file__).parent / "static_profiles.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from routers import profiles, auth, scheduler  # noqa: E402

app.include_router(auth.router, prefix="/api/v1", tags=["auth"])
app.include_router(profiles.router, prefix="/api/v1", tags=["profiles"])
app.include_router(scheduler.router, prefix="/api/v1", tags=["scheduler"])


@app.get("/health", tags=["system"])
async def health():
    """Health-check для мониторинга иロード-балансера."""
    return {"status": "ok"}
