from collections import Counter
from datetime import date
from operator import itemgetter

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


def assert_rows(rows, columns, expected):
    assert isinstance(rows, list)
    keys = set(columns)
    assert all(isinstance(row, dict) and row.keys() == keys for row in rows)
    assert Counter(map(itemgetter(*columns), rows)) == Counter(expected)


def test_enrollment_outputs_preserve_transaction_member_and_plan_values(
    tmp_path, monkeypatch
):
    family = scenario_file("newborn_addition").read_text(encoding="ascii")
    # The child shares the subscriber ID and has a separate member ID.
    family = family.replace("REF*0F*444555667~", "REF*0F*444555666~")
    staggered = scenario_file("staggered_coverage").read_text(encoding="ascii")
    staggered = staggered.replace("*ZZ*IMETRIS        *", "*ZZ*SECOND SENDER  *", 1)
    staggered = staggered.replace("GS*BE*IMETRIS*CARRIER*", "GS*BE*GROUPSEND*GROUPRECV*", 1)
    path = tmp_path / "batch.edi"
    path.write_text(family + staggered, encoding="ascii")
    monkeypatch.setattr(
        database, "database_connection", lambda: pytest.fail("Valid file quarantined")
    )
    filepath, document = ingest_edi_files(str(path), validate_edi834)
    members, transactions, coverages = transform_edi834_files(filepath, document)
    organizations = ("IMETRIS CONSULTING", "FI", "111223344", "NATIONAL HEALTH", "FI", "999887766")
    assert_rows(
        transactions,
        (
            "transaction_index",
            "source_file",
            "isa_control",
            "sender_id",
            "gs_control",
            "st_control",
            "batch_reference",
            "file_effective_date",
            "receiver_id",
            "group_sender_id",
            "group_receiver_id",
            "file_creation_date",
            "file_creation_time",
            "sponsor_name",
            "sponsor_id_qualifier",
            "sponsor_id",
            "payer_name",
            "payer_id_qualifier",
            "payer_id",
        ),
        [
            (
                1, "batch.edi", "000000007", "IMETRIS", "7", "0007", "FILE007",
                date(2026, 10, 16), "CARRIER", "IMETRIS", "CARRIER", date(2026, 10, 16),
                "0815", *organizations,
            ),
            (
                2, "batch.edi", "000000008", "SECOND SENDER", "8", "0008", "FILE008",
                date(2026, 10, 16), "CARRIER", "GROUPSEND", "GROUPRECV", date(2026, 10, 16),
                "0830", *organizations,
            ),
        ],
    )
    assert all(isinstance(row["is_subscriber"], bool) for row in members)
    assert_rows(
        members,
        (
            "transaction_index",
            "subscriber_id",
            "edi_member_id",
            "id_qualifier",
            "first_name",
            "last_name",
            "is_subscriber",
            "relationship_code",
            "maintenance_type",
            "address_line_1",
            "address_line_2",
            "city",
            "state_code",
            "postal_code",
            "country_code",
            "maintenance_reason_code",
            "benefit_status_code",
            "employment_status_code",
            "employment_start_date",
            "phone_number",
            "birth_date",
            "sex_code",
        ),
        [
            (
                1,
                "444555666",
                "444555666",
                "34",
                "DAVID",
                "CHEN",
                True,
                "18",
                "001",
                "777 RIVER DR",
                None,
                "ANN ARBOR",
                "MI",
                "48105",
                None,
                "28", "A", "FT", None, None, date(1989, 11, 2), "M",
            ),
            (
                1,
                "444555666",
                "444555667",
                "34",
                "EMMA",
                "CHEN",
                False,
                "19",
                "021",
                None, None, None, None, None, None,
                "02", "A", None, None, None, date(2026, 10, 10), "F",
            ),
            (
                2,
                "777888999",
                "777888999",
                "34",
                "MIN",
                "KIM",
                True,
                "18",
                "021",
                "404 ERROR WAY",
                None,
                "DETROIT",
                "MI",
                "48226",
                None,
                "28", "A", "FT", None, None, date(1995, 2, 28), "M",
            ),
        ],
    )
    assert_rows(
        coverages,
        (
            "transaction_index",
            "edi_member_id",
            "plan_id",
            "policy_id",
            "coverage_type",
            "plan_description",
            "coverage_tier",
            "maintenance_type",
            "coverage_start_date",
            "coverage_end_date",
        ),
        [
            (
                2,
                "777888999",
                None,
                None,
                "DEN",
                "PREVENTATIVE DENTAL",
                "EMP",
                "021",
                date(2026, 12, 1),
                None,
            ),
            (
                1,
                "444555666",
                None,
                None,
                "HLT",
                "FAMILY PPO",
                "FAM",
                "001",
                date(2024, 1, 1),
                None,
            ),
            (
                1,
                "444555667",
                None,
                None,
                "HLT",
                "FAMILY PPO",
                "FAM",
                "021",
                date(2026, 10, 10),
                None,
            ),
            (
                2,
                "777888999",
                None,
                None,
                "HLT",
                "GOLD HMO",
                "EMP",
                "021",
                date(2026, 11, 1),
                None,
            ),
        ],
    )


def test_coverage_transformation_failure_persists_reason_array(postgres_connection):
    path = str(scenario_file("employee_termination"))
    filepath, document = ingest_edi_files(path, validate_edi834)
    assert filepath == path
    [member] = parsed_members(document)
    [plan] = member["2300"]
    [end_date] = plan["DTP"]
    # Inject the bad date after validation to exercise the transformation failure path.
    end_date["DTP03"] = "invalid-date"

    assert transform_edi834_files(filepath, document) is None

    [(source_file, reasons)] = postgres_connection.execute(
        "SELECT source_file, quarantine_reason FROM quarantine_table"
    ).fetchall()
    assert source_file == path
    [reason] = reasons
    assert reason.startswith("834 coverage transformation failed:")
    assert "invalid-date" in reason
