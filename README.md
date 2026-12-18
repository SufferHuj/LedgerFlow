# LedgerFlow

Асинхронный финтех-сервис счетов и переводов (`FastAPI` + `PostgreSQL 16` + `SQLAlchemy 2.0 Async` + `Alembic`) и тестовый фреймворк к нему (`httpx.AsyncClient`, `pytest-asyncio`, `websockets`, `respx`, `Schemathesis`, `Locust`, `Allure`).

Сделан как асинхронный контраст к синхронному `Cinescope`: здесь `asyncio` используется там, где без него реально неудобно — проверка гонок при параллельных списаниях, идемпотентность под нагрузкой, защита от deadlock на встречных переводах и тестирование real-time WebSocket-потока.

## Архитектура

- **`app/`** — тестируемый сервис:
  - Мультивалютные счета (`RUB`/`USD`/`EUR`), `NUMERIC(18, 2)` в Postgres и `Decimal` в Python без `float`, ограничения `CHECK` и `ON DELETE RESTRICT` на уровне схемы (`alembic/`).
  - Переводы блокируют оба счёта в порядке `ORDER BY id ASC FOR UPDATE` (исключает deadlock при встречных `A -> B` и `B -> A`) и защищены `Idempotency-Key` через транзакционный `pg_advisory_xact_lock`.
  - Двойная запись в `ledger_entries` (`DEBIT`/`CREDIT` с `balance_after`), WebSocket-брокер с публикацией строго после `commit()` (поэтому `uvicorn --workers 1`), неблокирующий `bcrypt` через `asyncio.to_thread` и ротация `refresh_tokens` в БД.
- **`framework/`** — компактный QA-фреймворк без зависимостей от `app/schemas.py`:
  - `requester.py` — `AsyncRequester` поверх `httpx.AsyncClient`: проверка статусов, Pydantic-валидация, шаги Allure, cURL-дампы, ретраи только на идемпотентные запросы (или `POST` с `Idempotency-Key`).
  - `api.py` — единый клиент `LedgerApi` с `.with_token(token)` и `.raw(...)` для негативных проверок.
  - `masking.py` — рекурсивная маскировка паролей, JWT (`eyJ...`), `Bearer`, `Cookie`, query-параметров и текстов исключений; в CI дополнена аудитом всех файлов `allure-results` (`scripts/audit_allure.py`).
  - `contracts.py`, `ws.py`, `db.py`, `seed.py` — независимые Pydantic-контракты, WebSocket-клиент с буферизацией, прямой `LedgerVerifier` по БД и воспроизводимый `--seed` с разделением под `pytest-xdist`.
- **`tests/` & `loadtests/`** — 6 слоёв проверки:
  - `tests/unit` (`-m unit`) — офлайн-тесты самого фреймворка на `respx`.
  - `tests/db` (`-m db`) — прямые async-проверки ограничений PostgreSQL и `rollback()`.
  - `tests/api` (`-m api`) — REST, auth/refresh/logout, RBAC (`USER`/`ADMIN`), заморозка, WebSocket.
  - `tests/concurrency` (`-m concurrency`) — гонки на `asyncio.gather` (double-spend, 20 повторов одного `Idempotency-Key`, 24 встречных перевода, параллельные пополнения и WS-поток).
  - `tests/e2e`, `tests/contract` — сквозная сверка `HTTP == WS == PostgreSQL` и фаззинг OpenAPI через `Schemathesis`.
  - `loadtests/` — нагрузочный профиль `Locust` с SLA-гейтом (`p95`, `fail_ratio`) и глобальная сверка двойной записи по всей БД (`python -m loadtests.reconcile`).

## Локальный запуск (Windows PowerShell + Docker)

Поднять Postgres и API:

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait
Invoke-RestMethod http://127.0.0.1:8000/health
```

Поставить окружение по lockfile:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

Запуск проверок:

```powershell
# Офлайн unit-тесты (Docker не нужен)
.\.venv\Scripts\python.exe -m pytest tests/unit -v

# Весь набор с фиксированным seed или параллельно через xdist
.\.venv\Scripts\python.exe -m pytest -v --seed=20261218
.\.venv\Scripts\python.exe -m pytest tests/unit tests/db tests/api -n 2 -q --seed=20261218

# Нагрузка Locust + глобальная сверка двойной записи
.\.venv\Scripts\python.exe -m locust -f loadtests/locustfile.py --headless -u 20 -r 5 -t 15s --host http://127.0.0.1:8000 --only-summary
.\.venv\Scripts\python.exe -m loadtests.reconcile

# Миграции, линтеры и типизация
.\.venv\Scripts\python.exe -m alembic check
.\.venv\Scripts\python.exe -m ruff check app framework tests loadtests alembic scripts
.\.venv\Scripts\python.exe -m ruff format --check app framework tests loadtests alembic scripts
.\.venv\Scripts\python.exe -m mypy app framework tests loadtests alembic scripts
```

## CI и Allure

Живой отчёт последнего прогона `main`: https://sufferhuj.github.io/LedgerFlow/

Пайплайн [`.github/workflows/ci.yml`](.github/workflows/ci.yml) гоняет `ruff` + `mypy` + `tests/unit`, затем на `postgres:16-alpine` проверяет `alembic upgrade -> downgrade -> upgrade -> check`, `xdist -n 2`, все интеграционные/конкурентные/контрактные тесты с порогом покрытия `framework >= 85%`, `Locust` + `reconcile`, аудит `allure-results` на утечки секретов и деплой отчёта с историей трендов на GitHub Pages.
