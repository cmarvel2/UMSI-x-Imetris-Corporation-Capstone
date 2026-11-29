"""PostgreSQL tests use a session-local quarantine table and roll back."""

from uuid import UUID

import pytest

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.common import database, edi_parser
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.integration


def test_quarantine_round_trips_reason_array_and_database_defaults(postgres_connection):
    source = "incoming/O'Brien'); DROP TABLE quarantine_table; --.edi"
    reasons = [
        "Invalid date",
        "Comma, quote ' and Unicode é",
        "Repeated reason",
        "Repeated reason",
    ]

    database.quarantine(source, reasons)

    rows = postgres_connection.execute(
        "SELECT quarantine_id, quarantined_at, source_file, quarantine_reason, "
        "resolution_status, resolved_at, CURRENT_TIMESTAMP FROM quarantine_table"
    ).fetchall()
    assert len(rows) == 1
    identifier, timestamp, stored_source, stored_reasons, status, resolved_at, now = (
        rows[0]
    )
    assert isinstance(identifier, UUID)
    assert timestamp == now
    assert stored_source == source
    assert stored_reasons == reasons
    assert status == "unresolved"
    assert resolved_at is None


def test_only_rejected_files_are_quarantined(postgres_connection):
    path = scenario_file("formatting_errors")

    assert edi_parser.ingest_edi_files(str(path), validate_edi834) == (None, None)

    valid_path = scenario_file("employee_termination")
    filepath, result = edi_parser.ingest_edi_files(str(valid_path), validate_edi834)
    assert filepath == str(valid_path)
    assert result["source_file"] == valid_path.name

    rows = postgres_connection.execute(
        "SELECT source_file, quarantine_reason FROM quarantine_table"
    ).fetchall()
    assert len(rows) == 1
    source, reasons = rows[0]
    assert source == str(path)
    assert any("invalid date" in reason for reason in reasons)
    assert any("Maintenance Type Code" in reason for reason in reasons)
