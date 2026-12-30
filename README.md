# LedgerFlow

[![CI](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml)
[![Allure Report](https://img.shields.io/badge/Allure-Report-FF6C37)](https://sufferhuj.github.io/LedgerFlow/)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)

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
