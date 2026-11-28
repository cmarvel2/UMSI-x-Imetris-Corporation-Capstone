import os
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.scenarios import scenario_file

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "unit: isolated logic; Pyx12 and database boundaries are replaced"
    )
    config.addinivalue_line(
        "markers",
        "integration: real EDI files and Pyx12; database cases use the application's POSTGRES_* settings",
    )


@pytest.fixture
def edi834_text():
    family = scenario_file("clean_family").read_text(encoding="ascii")
    return family.replace(
        "N1*P5*", "QTY*TO*3~\nQTY*ET*1~\nQTY*DT*2~\nN1*P5*", 1
    ).replace("SE*32*", "SE*35*")


@pytest.fixture
def postgres_connection(monkeypatch):
    """Use prototype settings from the environment or .env, with rollback."""
    from umsi_x_imetris_corporation_capstone.common import database

    # Read only PostgreSQL settings. Exported values take priority over .env.
    settings = {"POSTGRES_HOST": "localhost", "POSTGRES_PORT": "5433"}
    environment_file = PROJECT_ROOT / ".env"
    if environment_file.is_file():
        for line in environment_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            key = key.strip()
            if not separator or key not in {
                "POSTGRES_HOST",
                "POSTGRES_PORT",
                "POSTGRES_USER",
                "POSTGRES_PASSWORD",
            }:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] in {"'", '"'} and value[-1] == value[0]:
                value = value[1:-1]
            else:
                value = value.split(" #", 1)[0].rstrip()
            settings[key] = value
    for key, value in settings.items():
        if key not in os.environ:
            monkeypatch.setenv(key, value)

    with (
        database.database_connection() as connection,
        connection.transaction(force_rollback=True),
    ):
        # The session-local table shadows any permanent table of this name.
        connection.execute(
            "CREATE TEMP TABLE quarantine_table (LIKE public.quarantine_table INCLUDING ALL)"
        )

        @contextmanager
        def borrow_test_connection():
            with connection.transaction():
                yield connection

        monkeypatch.setattr(database, "database_connection", borrow_test_connection)
        yield connection
