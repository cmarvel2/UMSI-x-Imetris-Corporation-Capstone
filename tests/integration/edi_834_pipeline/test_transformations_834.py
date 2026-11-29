from datetime import date

import pytest

from tests.scenarios import members as parsed_members
from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.common import database
from umsi_x_imetris_corporation_capstone.common.edi_parser import ingest_edi_files
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.transformations_834 import (
    transform_edi834_files,
)
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.integration


def test_enrollment_outputs_preserve_transaction_member_and_plan_values(
    tmp_path, monkeypatch
):
    family = scenario_file("newborn_addition").read_text(encoding="ascii")
    # The child shares the subscriber ID and has a separate member ID.
    family = family.replace("REF*0F*444555667~", "REF*0F*444555666~")
    path = tmp_path / "batch.edi"
    path.write_text(
        family + scenario_file("staggered_coverage").read_text(encoding="ascii"),
        encoding="ascii",
    )
    monkeypatch.setattr(
        database, "database_connection", lambda: pytest.fail("Valid file quarantined")
    )
    filepath, document = ingest_edi_files(str(path), validate_edi834)
    members, transactions, coverages = transform_edi834_files(filepath, document)
    for frame in (transactions, members, coverages):
        assert {"transaction_index", "member_index"}.isdisjoint(frame.columns)

    assert transactions.select(
        "source_file",
        "isa_control",
        "gs_control",
        "st_control",
        "batch_reference",
        "file_effective_date",
    ).sort("isa_control", "gs_control", "st_control").rows() == [
        ("batch.edi", "000000007", "7", "0007", "FILE007", date(2026, 10, 16)),
        ("batch.edi", "000000008", "8", "0008", "FILE008", date(2026, 10, 16)),
    ]
    assert members.select(
        "subscriber_id",
        "edi_member_id",
        "first_name",
        "last_name",
        "is_subscriber",
        "relationship_code",
        "maintenance_type",
    ).sort("edi_member_id").rows() == [
        ("444555666", "444555666", "DAVID", "CHEN", True, "18", "001"),
        ("444555666", "444555667", "EMMA", "CHEN", False, "19", "021"),
        ("777888999", "777888999", "MIN", "KIM", True, "18", "021"),
    ]
    assert coverages.select(
        "coverage_type",
        "plan_description",
        "coverage_tier",
        "maintenance_type",
        "coverage_start_date",
        "coverage_end_date",
    ).sort("coverage_type", "coverage_start_date").rows() == [
        ("DEN", "PREVENTATIVE DENTAL", "EMP", "021", date(2026, 12, 1), None),
        ("HLT", "FAMILY PPO", "FAM", "001", date(2024, 1, 1), None),
        ("HLT", "FAMILY PPO", "FAM", "021", date(2026, 10, 10), None),
        ("HLT", "GOLD HMO", "EMP", "021", date(2026, 11, 1), None),
    ]


def test_coverage_transformation_failure_persists_reason_array(postgres_connection):
    path = str(scenario_file("employee_termination"))
    filepath, document = ingest_edi_files(path, validate_edi834)
    assert filepath == path
    [member] = parsed_members(document)
    [plan] = member["2300"]
    [end_date] = plan["DTP"]
    # Inject the bad date after validation to exercise the transformation failure path.
    end_date["DTP03"] = "20260230"

    assert transform_edi834_files(filepath, document) is None

    [(source_file, reasons)] = postgres_connection.execute(
        "SELECT source_file, quarantine_reason FROM quarantine_table"
    ).fetchall()
    assert source_file == path
    [reason] = reasons
    assert reason.startswith("834 coverage transformation failed:")
    assert "coverage_end_date" in reason
