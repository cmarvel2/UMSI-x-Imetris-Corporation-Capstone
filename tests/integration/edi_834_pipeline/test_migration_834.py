from pathlib import Path
from uuid import UUID, uuid4

import pytest

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.run_pipeline_834 import (
    run_edi834_pipeline,
)

pytestmark = pytest.mark.integration


def test_v7_preserves_legacy_coverage_without_guessing_member_namespace(
    postgres_connection,
):
    migrations = Path(__file__).resolve().parents[3] / "db" / "migrations"
    migration_files = sorted(
        migrations.glob("V*__*.sql"),
        key=lambda path: int(path.name[1:].split("__", 1)[0]),
    )
    schema = "upgrade_" + uuid4().hex
    postgres_connection.execute(f"CREATE SCHEMA {schema}")
    postgres_connection.execute(f"SET LOCAL search_path TO {schema}, pg_temp")

    for migration in migration_files[:6]:
        postgres_connection.execute(migration.read_text())
    postgres_connection.execute("INSERT INTO transaction_data DEFAULT VALUES")
    postgres_connection.execute(
        "INSERT INTO member_data(transaction_id, edi_member_id) VALUES (1,'100200300')"
    )
    postgres_connection.execute(
        "INSERT INTO coverage_data(member_id,plan_id,policy_id) VALUES (1,'old-plan','old-policy')"
    )
    postgres_connection.execute(migration_files[6].read_text())
    member, qualifier, namespace, plan = postgres_connection.execute(
        """SELECT member_id, id_qualifier, id_namespace, plan_id
           FROM member_data JOIN coverage_data USING(member_id)"""
    ).fetchone()
    assert isinstance(member, UUID)
    assert (qualifier, namespace, plan) == (None, None, "old-plan")

    # The current loader expects the latest schema.
    for migration in migration_files[7:]:
        postgres_connection.execute(migration.read_text())
    assert postgres_connection.execute(
        "SELECT sender_id FROM transaction_data"
    ).fetchall() == [(None,)]

    run_edi834_pipeline(str(scenario_file("single_new_hire")))
    assert postgres_connection.execute(
        "SELECT count(*) FROM member_data"
    ).fetchone() == (1,)
    assert (
        "legacy namespace"
        in postgres_connection.execute(
            "SELECT quarantine_reason[1] FROM quarantine_table"
        ).fetchone()[0]
    )
