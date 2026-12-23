from pydantic_settings import BaseSettings
from functools import lru_cache

class Settings(BaseSettings):
    APP_NAME: str = "Dikidi Parser"
    DEBUG: bool = True
    
    DATABASE_URL: str = "sqlite+aiosqlite:///./dikidi.db"
    
    SECRET_KEY: str = "super-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days

    class Config:
        env_file = ".env"

@lru_cache()
def get_settings():
    return Settings()