# LedgerFlow — Async Fintech SUT & QA Automation Framework

Асинхронный проект автоматизации тестирования на Python (`httpx.AsyncClient`, `pytest-asyncio`, `SQLAlchemy 2.0 Async`, `websockets`, `respx`, `Schemathesis`, `Allure`) поверх собственного сервиса счетов и переводов на `FastAPI` и `PostgreSQL 16`.

Проект собран в пару к синхронному `Cinescope` (`requests` + `Playwright` + `SQLAlchemy sync`), чтобы на предметной области платежей показать задачи, где `asyncio` действительно нужен: гонки при параллельных списаниях, идемпотентность переводов, отсутствие взаимных блокировок при встречных проводках и тестирование real-time потока событий по WebSocket.

---

## Что внутри тестируемого сервиса (`app/`)

`LedgerFlow` реализует мультивалютные счета (`RUB`, `USD`, `EUR`), переводы между счетами, выписку по двойной записи (`ledger_entries`), ролевую модель `USER` / `ADMIN` и WebSocket-уведомления.

Ключевые технические детали бэкенда:

- **Деньги без `float`:** в PostgreSQL используется `NUMERIC(18, 2)` с ограничениями `CHECK (balance >= 0)` и `CHECK (amount > 0)`, в Python и Pydantic — `Decimal` с запретом `NaN`/`Infinity` и сериализацией в строку фиксированной точности (`"150.00"`).
- **Защита от гонок и deadlock:** при переводе оба счёта блокируются одним запросом в порядке возрастания первичного ключа (`SELECT ... FROM accounts WHERE id IN (...) ORDER BY id ASC FOR UPDATE`). Фиксированный порядок блокировок исключает `DeadlockDetectedError` при одновременных встречных переводах `A -> B` и `B -> A`.
- **Атомарная идемпотентность (`Idempotency-Key`):** перед проверкой таблицы `idempotency_records` берётся транзакционный `pg_advisory_xact_lock` по хешу `(user_id, endpoint, idempotency_key)`. При пачке одновременных повторов проводка выполняется ровно один раз, дубликаты получают `200 OK` с заголовком `X-Idempotent-Replayed: true`, а попытка переиспользовать ключ с изменённой суммой или счётом отклоняется с `409 Conflict`.
- **Инвариант двойной записи:** каждый перевод атомарно создаёт две записи в `ledger_entries` (`DEBIT` и `CREDIT`) с фиксацией `balance_after`; внешние ключи защищены `ON DELETE RESTRICT`.
- **WebSocket-поток событий (`/api/v1/ws/accounts/{account_id}`):** подписка регистрируется до чтения начального снимка баланса из БД, а события (`account.deposited`, `transfer.debit`, `transfer.credit`, `account.status_changed`) публикуются строго после `session.commit()`. Брокер подписок работает в памяти процесса, поэтому `Uvicorn` запускается с `--workers 1` (для горизонтального масштабирования его нужно выносить в Redis Pub/Sub или `PostgreSQL LISTEN/NOTIFY`).
- **Неблокирующий `bcrypt` и защита аутентификации:** хеширование паролей обёрнуто в `asyncio.to_thread`, при отсутствии email выполняется dummy-проверка против константного хеша (защита от timing-перебора), а `refresh`-токены хранятся в таблице `refresh_tokens` с одноразовой ротацией `jti` и явным отзывом через `POST /api/v1/auth/logout`.

---

## Устройство QA-фреймворка (`framework/`)

- **`AsyncRequester` (`framework/http/requester.py`):** обёртка над `httpx.AsyncClient` с проверкой `expected_status`, валидацией ответов через Pydantic v2, шагами Allure и сборкой cURL. Автоматические ретраи на сетевые ошибки и `502/503/504` по умолчанию разрешены только для идемпотентных методов (`GET/HEAD/OPTIONS/PUT/DELETE`) и `POST`-запросов с заголовком `Idempotency-Key`.
- **Рекурсивная маскировка секретов (`framework/utils/masking.py`):** редактирует пароли, JWT (`eyJ...`), `Bearer`, `Cookie`, `Set-Cookie`, секреты в query-параметрах URL, дампах cURL, вложениях Allure и текстах исключений (включая `ValidationError.errors(include_input=False)`). В CI добавлен автоматический аудит сгенерированных файлов `allure-results` на отсутствие сырых токенов и паролей.
- **Независимые контрактные модели (`framework/models/contracts.py`):** тесты не импортируют `app/schemas/` — схемы ответов описаны отдельно, включая строгую проверку строкового формата сумм `^\d+\.\d{2}$`.
- **`AsyncWSClient` (`framework/ws/client.py`):** асинхронный контекстный менеджер на базе `websockets` с буферизацией входящего потока, передачей JWT в заголовке `Authorization` и выгрузкой замаскированных событий в Allure.
- **Прямой инспектор БД (`framework/db/assertions.py`):** `LedgerVerifier` на отдельной фабрике `AsyncSession` проверяет бухгалтерское тождество `accounts.balance == SUM(CREDIT) - SUM(DEBIT)` и сохранение общей денежной массы после конкурентных прогонов.
- **Воспроизводимый `--seed` (`framework/utils/seed.py`):** задаёт seed для `random.Random` и локального экземпляра `Faker`, детерминированно сдвигает его по индексу воркера `PYTEST_XDIST_WORKER` (`gw0`, `gw1`, ...) и добавляет сессионный `run_nonce` в уникальные идентификаторы БД, чтобы повторные запуски с тем же `--seed` на локальном томе PostgreSQL не падали на исторических записях.

---

## Слои тестов (`tests/`)

| Слой | Путь и маркер | Что проверяет |
| :--- | :--- | :--- |
| **1. Unit** | `tests/unit/` (`-m unit`) | Офлайн-тесты самого фреймворка через `respx` (без БД и Docker): маскировка секретов, cURL, политика ретраев, `--seed` и сдвиг под `xdist`. |
| **2. Database** | `tests/db/` (`-m db`) | Прямые async-тесты схемы PostgreSQL (`SQLAlchemy 2.0` + `asyncpg`): `UNIQUE`, `CHECK (balance >= 0)`, запрет перевода самому себе на уровне БД, `ON DELETE RESTRICT`, атомарность `rollback()`. |
| **3. API & WS** | `tests/api/` (`-m api`) | Функциональные тесты `Auth`, `Accounts`, `Transfers`, защита от путаницы `access`/`refresh` токенов, фильтрация NUL-байтов, RBAC (`USER` vs `ADMIN`), заморозка счёта, WebSocket-события и закрытие с кодом `1008` при нарушении прав. |
| **4. Concurrency** | `tests/concurrency/` (`-m concurrency`) | Гонки на `asyncio.gather`: 25 одновременных списаний при балансе на 10 операций (0 овердрафтов), 20 одновременных запросов с одним `Idempotency-Key` (ровно 1 проводка в БД) + подмена суммы, 24 встречных перевода `A <-> B` без deadlock, пачка параллельных переводов при активном WebSocket-слушателе. |
| **5. E2E & Contract** | `tests/e2e/`, `tests/contract/` (`-m "e2e or contract"`) | Трёхсторонняя сверка `HTTP API == WebSocket == PostgreSQL ledger` на цепочке переводов и заморозке; property-based фаззинг всех ручек `/openapi.json` через `Schemathesis`. |
| **6. Load & Reconcile** | `loadtests/locustfile.py`, `loadtests/reconcile.py` | Смешанный нагрузочный профиль `Locust` (регистрации, балансы, P2P-переводы, идемпотентные повторы, выписки) с автоматическим SLA-гейтом (`p95`, `fail_ratio`) и глобальной SQL-сверкой двойной записи по всей БД. |

---

## Локальный запуск (Windows PowerShell 5.1 + Docker)

### 1. Поднять PostgreSQL 16 и API в Docker

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait
Invoke-RestMethod http://127.0.0.1:8000/health
```

### 2. Установить виртуальное окружение и зависимости

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 3. Запустить тесты

```powershell
# Офлайн unit-тесты фреймворка (работают даже при остановленном Docker)
.\.venv\Scripts\python.exe -m pytest tests/unit -v

# Полный прогон всех 5 слоёв с фиксированным seed
.\.venv\Scripts\python.exe -m pytest -v --seed=20261218

# Параллельный запуск изолированных слоёв через pytest-xdist
.\.venv\Scripts\python.exe -m pytest tests/unit tests/db tests/api -n 2 -v --seed=20261218

# Отдельно конкурентные гонки или контрактный фаззинг Schemathesis
.\.venv\Scripts\python.exe -m pytest -m concurrency -v
.\.venv\Scripts\python.exe -m pytest -m contract -v

# Headless-прогон нагрузки Locust (20 пользователей, 15 секунд) + глобальная сверка БД
.\.venv\Scripts\python.exe -m locust -f loadtests/locustfile.py --headless -u 20 -r 5 -t 15s --host http://127.0.0.1:8000 --only-summary
.\.venv\Scripts\python.exe -m loadtests.reconcile

# Проверка миграций Alembic и отсутствия расхождений с ORM-моделями
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic check
```

### 4. Линтеры, типизация и локальный Allure-отчёт

```powershell
.\.venv\Scripts\python.exe -m ruff check app framework tests
.\.venv\Scripts\python.exe -m ruff format --check app framework tests
.\.venv\Scripts\python.exe -m mypy app framework tests

# Если установлен Allure CLI:
allure serve allure-results
```

---

## CI/CD и Allure Report

Живой отчёт последнего прогона `main`: **https://sufferhuj.github.io/LedgerFlow/**

Пайплайн [`.github/workflows/ci.yml`](.github/workflows/ci.yml) разделён на четыре джобы:
1. **`quality-and-unit`** — `ruff check`, `ruff format --check`, `mypy` и офлайн `tests/unit` без БД.
2. **`async-integration-suite`** — поднимает сервисный контейнер `postgres:16-alpine`, стартует `LedgerFlow API`, гоняет `db`, `api`, `concurrency`, `e2e` и `contract` (`Schemathesis`), проверяет `allure-results` на отсутствие утечек секретов и публикует таблицу результатов с `--seed` в `$GITHUB_STEP_SUMMARY`.
3. **`build-allure-report`** — подтягивает прошлую папку `history/` с GitHub Pages для сохранения графиков трендов, собирает HTML-отчёт и выгружает Pages-артефакт.
4. **`deploy-allure-pages`** — изолированный деплой артефакта на GitHub Pages с минимальными правами (`pages: write`, `id-token: write`).
