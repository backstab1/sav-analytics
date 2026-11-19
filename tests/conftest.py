"""Общая настройка тестов.

`SAV_ANALYTICS_TEST_DATABASE_URL` — адрес сервера PostgreSQL (базу в нём
можно указать любую). С ним каждое хранилище, созданное без явного адреса,
получает свою чистую базу на этом сервере, и весь набор проходит на
PostgreSQL, а не на SQLite. Так CI проверяет production-диалект.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url

from sav_analytics.repository import store

POSTGRES_URL = os.environ.get("SAV_ANALYTICS_TEST_DATABASE_URL")

# Сотни сценариев API проверяют предметную логику, а не вход: авторизация
# в них выключена. Её собственные проверки — `test_auth.py`, где она
# включается явно.
os.environ.setdefault("SAV_ANALYTICS_AUTH_ENABLED", "false")


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """Настройки читаются заново в каждом тесте.

    Автоматическая фикстура разбирается последней — после того как
    monkeypatch вернул переменные окружения. Иначе фоновый поток очереди
    мог закэшировать настройки теста с подменённой базой, и следующие тесты
    шли бы в уже удалённую базу.
    """
    from sav_analytics.api_dependencies import get_settings

    get_settings.cache_clear()
    yield
    # Each test owns its repository. Old maintenance loops otherwise keep
    # polling removed repositories and compete with the next test's jobs.
    from sav_analytics.jobs.dispatch import shutdown_background

    shutdown_background()
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _postgres_per_test(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    if not POSTGRES_URL:
        yield
        return
    server = make_url(POSTGRES_URL)
    admin = sa.create_engine(server.set(database="postgres"), isolation_level="AUTOCOMMIT")
    created: dict[Path, str] = {}

    def database_for(root: Path) -> str:
        key = root.resolve()
        if key not in created:
            name = f"sav_test_{uuid4().hex[:12]}"
            with admin.connect() as connection:
                connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
            created[key] = server.set(database=name).render_as_string(hide_password=False)
        return created[key]

    monkeypatch.setattr(store, "default_database_url", database_for)
    yield
    from sav_analytics.db import dispose_engines

    dispose_engines()
    with admin.connect() as connection:
        for url in created.values():
            connection.exec_driver_sql(
                f'DROP DATABASE IF EXISTS "{make_url(url).database}" WITH (FORCE)'
            )
    admin.dispose()
