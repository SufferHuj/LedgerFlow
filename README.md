# LedgerFlow

[![CI & Allure Report](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml)
[![Allure Report](https://img.shields.io/badge/Allure_Report-GitHub_Pages-FF6C37?logo=qameta&logoColor=white)](https://sufferhuj.github.io/LedgerFlow/)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Framework Coverage](https://img.shields.io/badge/Framework_Coverage-97.23%25-brightgreen)](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml)
[![Allure Secret Audit](https://img.shields.io/badge/Secret_Leaks-0-success)](https://github.com/SufferHuj/LedgerFlow/actions/workflows/ci.yml)

**LedgerFlow** — сервис счетов и переводов на FastAPI и асинхронный тестовый фреймворк для него. Тесты проверяют, что при одновременных переводах деньги не списываются дважды, а ответы API, события WebSocket и проводки в PostgreSQL согласуются между собой.

**Стек** — Python 3.12+, FastAPI, SQLAlchemy, PostgreSQL 16, Alembic, pytest-asyncio, HTTPX, Schemathesis, Locust, Docker, GitHub Actions и Allure.

## Архитектура и уровни тестирования

| Набор | Что проверяется |
| --- | --- |
| [Unit](tests/unit/) | HTTP-клиент, обработка ошибок и маскировка секретов без подключения к сервису и БД |
| [База данных](tests/db/) | Ограничения PostgreSQL и откат транзакций |
| [API](tests/api/) | Авторизация, права доступа, управление счетами и уведомления WebSocket |
| [Конкурентные операции](tests/concurrency/) | Одновременные списания, встречные переводы и повторные запросы с одним `Idempotency-Key` |
| [E2E](tests/e2e/) | Соответствие ответа API, события WebSocket и записей в БД для одной операции |
| [Контракты](tests/contract/) | Соответствие ответов API схеме OpenAPI на примерах, сгенерированных Schemathesis |
| [Нагрузка](loadtests/) | Время ответа, доля ошибок и соответствие балансов проводкам после нагрузки |

[Сервис](app/services/transfer_service.py) проводит списание и зачисление в одной транзакции. После её фиксации он публикует события WebSocket.

[Фреймворк](framework/) работает с сервисом через HTTP и WebSocket. Для проверки данных он использует собственные [модели ответов](framework/contracts.py). [LedgerVerifier](framework/db.py) сверяет балансы с проводками напрямую в PostgreSQL, без ORM-моделей приложения.

## Структура проекта

```text
app/                приложение FastAPI и бизнес-логика
alembic/            миграции базы данных
framework/          клиенты API и WebSocket, контракты, генераторы данных и проверки БД
tests/              тесты pytest и общие фикстуры
loadtests/          сценарии Locust и сверка проводок
scripts/            проверка результатов Allure и сводка CI
docker-compose.yml  локальный сервис и PostgreSQL
```

## Установка и быстрый старт

```bash
git clone https://github.com/SufferHuj/LedgerFlow.git
cd LedgerFlow
python -m venv .venv
```

Активируйте окружение командой `source .venv/bin/activate` в Bash/Zsh или `.\.venv\Scripts\Activate.ps1` в PowerShell. Установите зависимости и запустите модульные тесты. Docker для этого не нужен.

```bash
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .
python -m pytest tests/unit -v
```

## Запуск тестов

### Локальный сервис и PostgreSQL

**Используйте отдельную тестовую БД.** [Фикстура БД](tests/db/conftest.py) откатывает изменения в `tests/db/` после каждого теста. Операции через API сохраняются для сверки балансов и проводок.

Скопируйте [`.env.example`](.env.example) в `.env` в корне проекта. Запустите [Docker Compose](docker-compose.yml). При старте контейнера API Alembic применит миграции.

```bash
docker compose up -d --build --wait
```

Состояние сервиса можно проверить по адресу `http://127.0.0.1:8000/health`.

```bash
python -m pytest -v --seed=20261218                     # все тесты pytest
python -m pytest tests/concurrency -v                   # конкурентные операции
python -m pytest tests/unit tests/db tests/api -n 2     # параллельно в двух процессах
```

Параметр `--seed` задаёт начальное значение для генераторов данных. Фреймворк также добавляет случайный идентификатор запуска к адресам электронной почты и ключам идемпотентности.

### Нагрузочное тестирование

```bash
python -m locust -f loadtests/locustfile.py --headless -u 15 -r 5 -t 12s --host http://127.0.0.1:8000 --only-summary
python -m loadtests.reconcile
```

После нагрузки [скрипт сверки](loadtests/reconcile.py) проверяет, что баланс каждого счёта равен разнице между зачислениями и списаниями. Для переводов суммы списаний и зачислений по всем счетам должны совпадать.

## CI и отчёты

При каждом push в `main` [GitHub Actions](.github/workflows/ci.yml) запускает Ruff, mypy и модульные тесты. Затем CI проверяет миграции Alembic, параллельный запуск через pytest-xdist, интеграционные сценарии и работу сервиса под нагрузкой.

Для успешного прогона покрытие `framework/` должно быть не ниже 85%, доля ошибок в Locust — не выше 1%, а 95-й процентиль времени ответа — не выше 800 мс.

Перед публикацией [отчёта Allure](https://sufferhuj.github.io/LedgerFlow/) на GitHub Pages CI [проверяет результаты](scripts/audit_allure.py) на наличие незамаскированных JWT и тестовых паролей.

<details>
<summary>Локальный отчёт Allure и проверки кода</summary>

pytest сохраняет результаты в `allure-results/`. Для просмотра отчёта понадобится Allure CLI.

```bash
allure serve allure-results
```

```bash
python -m alembic check
python -m ruff check app framework tests loadtests alembic scripts
python -m ruff format --check app framework tests loadtests alembic scripts
python -m mypy app framework tests loadtests alembic scripts
```

</details>
