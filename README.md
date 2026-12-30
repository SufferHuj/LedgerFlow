# LedgerFlow

[![CI](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml)
[![Allure Report](https://img.shields.io/badge/Allure-Report-FF6C37)](https://sufferhuj.github.io/LedgerFlow/)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)

**English** · [Русский](#ru)

LedgerFlow combines a FastAPI service for accounts and transfers with an asynchronous test framework. The tests check for double spending and reconcile API responses with WebSocket events and PostgreSQL ledger entries.

**Stack** — pytest, pytest-asyncio, HTTPX, FastAPI, SQLAlchemy, PostgreSQL 16, Alembic, Schemathesis, Locust, Docker.

## Test suites

| Suite | What it checks |
| --- | --- |
| [Unit](tests/unit/) | HTTP client, error handling, and secret masking |
| [API](tests/api/) | Authorization, account access, and WebSocket notifications |
| [Database](tests/db/) | PostgreSQL constraints and transaction rollback |
| [E2E](tests/e2e/) | Consistency of API responses, WebSocket events, and database records |
| [Concurrency](tests/concurrency/) | Concurrent debits and retries with the same `Idempotency-Key` |
| [Contracts](tests/contract/) | API response validation against the OpenAPI schema using Schemathesis |
| [Load](loadtests/) | Response times, failure rate, and balance reconciliation after a load test |

## Project structure

The [service](app/services/transfer_service.py) commits both sides of a transfer in one transaction before publishing WebSocket events. The framework validates responses against [its own models](framework/contracts.py) and [checks ledger entries](framework/db.py) directly in PostgreSQL.

```text
LedgerFlow/
├── app/                # FastAPI service and business logic
├── alembic/            # PostgreSQL migrations
├── framework/          # API and WebSocket clients, contracts, and DB checks
├── tests/              # Tests grouped by suite and shared fixtures
├── loadtests/          # Locust scenarios and ledger reconciliation
├── scripts/            # Report checks and CI summary
└── docker-compose.yml  # Local service and PostgreSQL
```

## Quick start

The unit tests run on Python 3.12 or later without Docker or access to external services.

```bash
git clone https://github.com/SufferHuj/LedgerFlow.git
cd LedgerFlow
python -m venv .venv
```

Activate the virtual environment with `source .venv/bin/activate` in Bash or Zsh, or `.\.venv\Scripts\Activate.ps1` in PowerShell. Then install the dependencies and run the tests.

```bash
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .
python -m pytest tests/unit -v
```

## Running tests

### Local service and database

Copy [`.env.example`](.env.example) to `.env` in the project root. Docker Compose starts PostgreSQL and the API, and Alembic applies the migrations.

```bash
docker compose up -d --build --wait
```

Check the API health endpoint at `http://127.0.0.1:8000/health`.

**Use a dedicated test database.** The [database fixture](tests/db/conftest.py) rolls back changes after each test in `tests/db/`. Operations performed through the API persist for later reconciliation.

```bash
python -m pytest -v                                  # All pytest suites
python -m pytest tests/concurrency -v                # Concurrency tests
python -m pytest tests/unit tests/db tests/api -n 2  # Two worker processes
```

### Load testing and balance reconciliation

Run Locust, then run the [reconciliation script](loadtests/reconcile.py). It checks that each account balance equals credits minus debits and that total outgoing transfers match total incoming transfers.

```bash
python -m locust -f loadtests/locustfile.py --headless -u 15 -r 5 -t 12s --host http://127.0.0.1:8000
python -m loadtests.reconcile
```

## CI and reports

On every push to `main`, [GitHub Actions](.github/workflows/ci.yml) runs Ruff, mypy, and unit tests. It then checks Alembic migrations, parallel test execution, integration scenarios, and service performance under load.

CI requires at least 85% coverage for `framework/`. In the Locust run, the failure rate must stay at or below 1% and the 95th-percentile response time at or below 800 ms.

Before publishing the [Allure report](https://sufferhuj.github.io/LedgerFlow/), CI [scans the results](scripts/audit_allure.py) for unmasked JWTs and test passwords.

<details>
<summary>Local Allure report and code checks</summary>

Install the Allure CLI to view the report. Use `--seed` to set the initial seed for the test data generators.

```bash
python -m pytest tests/unit --seed=42 --alluredir=allure-results
allure serve allure-results
```

```bash
python -m alembic check
python -m ruff check app framework tests loadtests alembic scripts
python -m ruff format --check app framework tests loadtests alembic scripts
python -m mypy app framework tests loadtests alembic scripts
```

</details>

---

<a name="ru"></a>

[English](#ledgerflow) · **Русский**

Сервис счетов и переводов на FastAPI и асинхронный тестовый фреймворк. Тесты проверяют защиту от двойного списания и сверяют ответы API с событиями WebSocket и проводками в PostgreSQL.

**Стек** — pytest, pytest-asyncio, HTTPX, FastAPI, SQLAlchemy, PostgreSQL 16, Alembic, Schemathesis, Locust, Docker.

## Что проверяется

| Набор | Основные проверки |
| --- | --- |
| [Unit](tests/unit/) | HTTP-клиент, обработка ошибок и маскировка секретов |
| [API](tests/api/) | Авторизация, доступ к счетам и уведомления WebSocket |
| [База данных](tests/db/) | Ограничения PostgreSQL и откат транзакций |
| [E2E](tests/e2e/) | Совпадение данных одной операции в API, WebSocket и БД |
| [Конкурентность](tests/concurrency/) | Параллельные списания и повторы с одним `Idempotency-Key` |
| [Контракты](tests/contract/) | Соответствие ответов API схеме OpenAPI с помощью Schemathesis |
| [Нагрузка](loadtests/) | Время ответа, доля ошибок и сверка балансов после нагрузки |

## Структура проекта

[Сервис](app/services/transfer_service.py) проводит списание и зачисление в одной транзакции, затем публикует события WebSocket. Фреймворк проверяет ответы по [собственным моделям](framework/contracts.py) и [сверяет проводки](framework/db.py) напрямую в PostgreSQL.

```text
LedgerFlow/
├── app/                # сервис FastAPI и бизнес-логика
├── alembic/            # миграции PostgreSQL
├── framework/          # клиенты API и WebSocket, контракты и сверка БД
├── tests/              # тесты по уровням и общие фикстуры
├── loadtests/          # сценарии Locust и сверка проводок
├── scripts/            # проверка отчётов и сводка CI
└── docker-compose.yml  # локальный сервис и PostgreSQL
```

## Быстрый старт

Для модульных тестов достаточно Python 3.12 или новее. Docker и доступ к внешним сервисам не требуются.

```bash
git clone https://github.com/SufferHuj/LedgerFlow.git
cd LedgerFlow
python -m venv .venv
```

Активируйте окружение командой `source .venv/bin/activate` в Bash/Zsh или `.\.venv\Scripts\Activate.ps1` в PowerShell. Затем установите зависимости и запустите тесты.

```bash
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .
python -m pytest tests/unit -v
```

## Запуск тестов

### Локальный сервис и база данных

Скопируйте [`.env.example`](.env.example) в `.env` в корне проекта. Docker Compose запустит PostgreSQL и API, а Alembic применит миграции.

```bash
docker compose up -d --build --wait
```

Проверить доступность API можно по адресу `http://127.0.0.1:8000/health`.

**Используйте отдельную тестовую БД.** [Фикстура](tests/db/conftest.py) откатывает изменения после каждого теста в `tests/db/`. Операции через API сохраняются для последующей сверки.

```bash
python -m pytest -v                                  # все тесты pytest
python -m pytest tests/concurrency -v                # конкурентные операции
python -m pytest tests/unit tests/db tests/api -n 2  # два процесса
```

### Нагрузка и сверка балансов

Запустите Locust и затем [сверку проводок](loadtests/reconcile.py). Скрипт проверяет, что баланс каждого счёта равен разнице между зачислениями и списаниями, а общие суммы переводов у отправителей и получателей совпадают.

```bash
python -m locust -f loadtests/locustfile.py --headless -u 15 -r 5 -t 12s --host http://127.0.0.1:8000
python -m loadtests.reconcile
```

## CI и отчёты

При каждом push в `main` [GitHub Actions](.github/workflows/ci.yml) запускает Ruff, mypy и модульные тесты, затем проверяет миграции Alembic, параллельный запуск, интеграционные сценарии и работу сервиса под нагрузкой.

Порог покрытия `framework/` составляет 85%. В Locust допустимая доля ошибок — до 1%, а 95-й процентиль времени ответа — до 800 мс.

Перед публикацией [отчёта Allure](https://sufferhuj.github.io/LedgerFlow/) CI [проверяет результаты](scripts/audit_allure.py) на наличие незамаскированных JWT и тестовых паролей.

<details>
<summary>Локальный отчёт Allure и проверки кода</summary>

Для просмотра отчёта установите Allure CLI. Параметр `--seed` задаёт начальное значение для генераторов тестовых данных.

```bash
python -m pytest tests/unit --seed=42 --alluredir=allure-results
allure serve allure-results
```

```bash
python -m alembic check
python -m ruff check app framework tests loadtests alembic scripts
python -m ruff format --check app framework tests loadtests alembic scripts
python -m mypy app framework tests loadtests alembic scripts
```

</details>
