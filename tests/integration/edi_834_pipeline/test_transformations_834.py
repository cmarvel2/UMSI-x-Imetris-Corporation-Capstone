from datetime import date

import pytest

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.common.edi_parser import parse_edi
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.transformations_834 import (
    coverage_data,
    member_data,
    transaction_data,
)
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.integration


def test_enrollment_rows_keep_their_envelope_member_and_plan(tmp_path):
    family = scenario_file("newborn_addition").read_text(encoding="ascii")
    # The child shares the subscriber ID and has a separate member ID.
    family = family.replace("REF*0F*444555667~", "REF*0F*444555666~")
    path = tmp_path / "batch.edi"
    path.write_text(
        family + scenario_file("staggered_coverage").read_text(encoding="ascii"),
        encoding="ascii",
    )
    assert validate_edi834(str(path)) == (True, None)
    document = parse_edi(str(path))

    transactions = transaction_data(document)
    assert transactions.select(
        "transaction_index",
        "source_file",
        "isa_control",
        "gs_control",
        "st_control",
        "batch_reference",
        "file_effective_date",
    ).sort("transaction_index").rows() == [
        (0, "batch.edi", "000000007", "7", "0007", "FILE007", date(2026, 10, 16)),
        (1, "batch.edi", "000000008", "8", "0008", "FILE008", date(2026, 10, 16)),
    ]
    members = member_data(document)
    assert members.select(
        "transaction_index",
        "member_index",
        "subscriber_id",
        "member_id",
        "first_name",
        "last_name",
        "is_subscriber",
        "relationship_code",
        "maintenance_type",
    ).sort("transaction_index", "member_index").rows() == [
        (0, 0, "444555666", "444555666", "DAVID", "CHEN", True, "18", "001"),
        (0, 1, "444555666", "444555667", "EMMA", "CHEN", False, "19", "021"),
        (1, 0, "777888999", "777888999", "MIN", "KIM", True, "18", "021"),
    ]
    coverages = coverage_data(document)
    assert coverages.select(
        "transaction_index",
        "member_index",
        "coverage_type",
        "plan_description",
        "coverage_tier",
        "maintenance_type",
        "coverage_start_date",
        "coverage_end_date",
    ).sort("transaction_index", "member_index", "coverage_type").rows() == [
        (0, 0, "HLT", "FAMILY PPO", "FAM", "001", date(2024, 1, 1), None),
        (0, 1, "HLT", "FAMILY PPO", "FAM", "021", date(2026, 10, 10), None),
        (1, 0, "DEN", "PREVENTATIVE DENTAL", "EMP", "021", date(2026, 12, 1), None),
        (1, 0, "HLT", "GOLD HMO", "EMP", "021", date(2026, 11, 1), None),
    ]
