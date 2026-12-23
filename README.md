# Dikidi Parser SaaS

Платформа для автоматического парсинга прайсов с Dikidi и генерации YML-файлов для Яндекс Карт и 2GIS.

## Быстрый старт

### 1. Клонирование
```bash
git clone https://github.com/shatoxa2/dikidi-parsing.git
cd dikidi-parsing
```

### 2. Настройка окружения
```bash
cp .env.example .env
# Отредактируйте .env под ваши нужды
```

### 3. Установка зависимостей
```bash
pip install -r requirements.txt
```

### 4. Запуск сервера
```bash
uvicorn main:app --reload
```

API будет доступно по адресу: `http://localhost:8000`

## Эндпоинты

- `POST /api/v1/profiles` — Создать профиль (dikidi_id, dikidi_url)
- `GET /api/v1/profiles/{id}` — Получить профиль с услугами

## Технологии

- Python 3.11+
- FastAPI
- SQLAlchemy (async)
- SQLite