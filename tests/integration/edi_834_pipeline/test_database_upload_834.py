from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.edi_834_pipeline import database_upload_834
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.run_pipeline_834 import (
    run_edi834_pipeline,
)

pytestmark = pytest.mark.integration

POLICY_A = (
    "HD*021**DEN*STANDARD DENTAL*EMP~",
    "DTP*348*D8*20260101~",
    "REF*CE*PLAN-01~",
    "REF*1L*POLICY-A~",
)
POLICY_B = (
    "HD*021**DEN*STANDARD DENTAL*EMP~",
    "DTP*348*D8*20260101~",
    "REF*CE*PLAN-01~",
    "REF*1L*POLICY-B~",
)
END_POLICY_B = (
    "HD*024**DEN~",
    "DTP*349*D8*20260201~",
    "REF*CE*PLAN-01~",
    "REF*1L*POLICY-B~",
)


@pytest.fixture
def enrollment_file(tmp_path):
    text = scenario_file("staggered_coverage").read_text(encoding="ascii")
    header, _, remainder = text.partition("HD*")
    trailers = remainder[remainder.index("SE*") :]
    member_id = uuid4().hex[:9]
    header = header.replace("777888999", member_id)

    def write(filename, *plans, member_action="021"):
        plans = [segment for plan in plans for segment in plan]
        # The fixture has twelve segments from ST through SE before adding coverage.
        path = tmp_path / filename
        path.write_text(
            header.replace("INS*Y*18*021", f"INS*Y*18*{member_action}")
            + "\n".join(plans)
            + "\n"
            + trailers.replace("SE*16*", f"SE*{12 + len(plans)}*"),
            encoding="ascii",
        )
        return str(path)

    return member_id, write


def test_enrollment_plan_replacement_and_invalid_files_end_to_end(
    postgres_connection, enrollment_file
):
    member_id, write = enrollment_file
    query = """
        SELECT c.plan_id, c.policy_id, c.coverage_start_date, c.coverage_end_date,
               c.is_active
        FROM coverage_data c JOIN member_data m USING (member_id)
        WHERE m.edi_member_id = %s
        ORDER BY c.plan_id, c.policy_id
    """
    initial = write("enroll.edi", POLICY_A, POLICY_B)
    run_edi834_pipeline(initial)
    unchanged_plan = ("PLAN-01", "POLICY-A", date(2026, 1, 1), None, True)
    assert postgres_connection.execute(query, (member_id,)).fetchall() == [
        unchanged_plan,
        ("PLAN-01", "POLICY-B", date(2026, 1, 1), None, True),
    ]

    replacement_plan = (
        "HD*021**DEN*ENHANCED DENTAL*EMP~",
        "DTP*348*D8*20260202~",
        "REF*CE*PLAN-02~",
        "REF*1L*POLICY-B~",
    )
    replacement = write(
        "replace-plan.edi", END_POLICY_B, replacement_plan, member_action="001"
    )
    run_edi834_pipeline(replacement)
    after_switch = [
        unchanged_plan,
        ("PLAN-01", "POLICY-B", date(2026, 1, 1), date(2026, 2, 1), False),
        ("PLAN-02", "POLICY-B", date(2026, 2, 2), None, True),
    ]
    assert postgres_connection.execute(query, (member_id,)).fetchall() == after_switch

    bad_format = write("bad-format.edi", POLICY_A, member_action="999")
    end_policy_a = (*END_POLICY_B[:-1], "REF*1L*POLICY-A~")
    phantom_plan = (*END_POLICY_B[:-2], "REF*CE*UNKNOWN-PLAN~", END_POLICY_B[-1])
    bad_switch = write(
        "bad-switch.edi", end_policy_a, phantom_plan, member_action="001"
    )
    run_edi834_pipeline(bad_format)
    run_edi834_pipeline(bad_switch)

    assert postgres_connection.execute(query, (member_id,)).fetchall() == after_switch
    recorded = postgres_connection.execute(
        """
        SELECT source_file FROM transaction_data
        WHERE source_file = ANY(%s) ORDER BY source_file
        """,
        ([Path(path).name for path in (initial, replacement, bad_format, bad_switch)],),
    ).fetchall()
    assert recorded == [("enroll.edi",), ("replace-plan.edi",)]
    rejected = postgres_connection.execute(
        "SELECT source_file, quarantine_reason FROM quarantine_table"
    ).fetchall()
    assert len(rejected) == 2
    quarantined = dict(rejected)
    assert quarantined.keys() == {bad_format, bad_switch}
    assert any("Maintenance Type Code" in reason for reason in quarantined[bad_format])
    assert any("did not match" in reason for reason in quarantined[bad_switch])


def test_later_file_updates_only_the_named_coverage(
    postgres_connection, enrollment_file
):
    member_id, write = enrollment_file
    query = """
        SELECT m.member_id, c.coverage_id, c.policy_id, c.coverage_start_date,
               c.coverage_end_date, c.plan_description, c.coverage_tier, c.is_active,
               c.coverage_type
        FROM coverage_data c
        JOIN member_data m USING (member_id)
        WHERE m.edi_member_id = %s
        ORDER BY c.policy_id
    """
    run_edi834_pipeline(write("initial.edi", POLICY_A, POLICY_B))
    before = postgres_connection.execute(query, (member_id,)).fetchall()
    assert [row[2:] for row in before] == [
        (
            "POLICY-A",
            date(2026, 1, 1),
            None,
            "STANDARD DENTAL",
            "EMP",
            True,
            "DEN",
        ),
        (
            "POLICY-B",
            date(2026, 1, 1),
            None,
            "STANDARD DENTAL",
            "EMP",
            True,
            "DEN",
        ),
    ]
    assert before[0][0] == before[1][0]
    assert before[0][1] != before[1][1]

    run_edi834_pipeline(write("termination.edi", END_POLICY_B))
    first, second = postgres_connection.execute(query, (member_id,)).fetchall()
    assert first == before[0]
    assert second[:2] == before[1][:2]
    assert second[2:] == (
        "POLICY-B",
        date(2026, 1, 1),
        date(2026, 2, 1),
        "STANDARD DENTAL",
        "EMP",
        False,
        "DEN",
    )

    run_edi834_pipeline(
        write(
            "corrected.edi",
            (
                "HD*001**VIS*CORRECTED VISION~",
                "DTP*348*D8*20260101~",
                "REF*CE*PLAN-01~",
                "REF*1L*POLICY-B~",
            ),
        )
    )
    unchanged, corrected = postgres_connection.execute(query, (member_id,)).fetchall()
    assert unchanged == first
    assert corrected == (*second[:5], "CORRECTED VISION", "EMP", False, "VIS")


def test_coverage_batch_applies_mixed_changes_in_file_order(
    postgres_connection, enrollment_file, tmp_path, monkeypatch
):
    member_id, write = enrollment_file
    monkeypatch.setattr(database_upload_834, "_COVERAGE_BATCH_SIZE", 2)
    corrected_add = ("HD*021**DEN*CORRECTED DENTAL~", *POLICY_B[1:])
    additions = Path(write("add.edi", POLICY_B)).read_text(encoding="ascii")
    termination = Path(write("end.edi", END_POLICY_B)).read_text(encoding="ascii")
    correction = Path(write("correct.edi", corrected_add)).read_text(encoding="ascii")
    batch = tmp_path / "batch.edi"
    batch.write_text(
        additions
        + termination.replace("000000008", "000000009")
        + correction.replace("000000008", "000000010"),
        encoding="ascii",
    )

    run_edi834_pipeline(str(batch))

    rows = postgres_connection.execute(
        """
        SELECT plan_description, coverage_tier, coverage_end_date, is_active,
               t.isa_control
        FROM coverage_data c
        JOIN member_data m USING (member_id)
        JOIN transaction_data t ON m.transaction_id = t.transaction_id
        WHERE m.edi_member_id = %s
        """,
        (member_id,),
    ).fetchall()
    assert rows == [("CORRECTED DENTAL", "EMP", date(2026, 2, 1), False, "000000010")]


def test_add_dependent_to_subscribers_existing_policy(postgres_connection, tmp_path):
    text = scenario_file("newborn_addition").read_text(encoding="ascii")
    header, details = text.split("INS*Y*", 1)
    subscriber, details = details.split("INS*N*", 1)
    dependent, trailers = details.split("SE*20*", 1)
    subscriber_id, dependent_id = uuid4().hex[:9], uuid4().hex[:9]
    for filename, member in (
        ("subscriber.edi", "INS*Y*" + subscriber.replace("HD*001", "HD*021")),
        (
            "dependent.edi",
            "INS*N*" + dependent.replace("REF*0F*444555667", "REF*0F*444555666"),
        ),
    ):
        body = (
            header
            + member.replace("444555666", subscriber_id).replace(
                "444555667", dependent_id
            )
            + "REF*CE*FAMILY-PLAN~\nREF*1L*FAMILY-POLICY~\n"
        )
        count = len(body[body.index("ST*") :].splitlines()) + 1
        path = tmp_path / filename
        path.write_text(f"{body}SE*{count}*{trailers}", encoding="ascii")
        run_edi834_pipeline(str(path))

    rows = postgres_connection.execute(
        """
        SELECT edi_member_id, subscriber_id, is_subscriber, relationship_code,
               plan_id, policy_id
        FROM coverage_data JOIN member_data USING (member_id)
        WHERE subscriber_id = %s
        ORDER BY is_subscriber DESC
        """,
        (subscriber_id,),
    ).fetchall()
    assert rows == [
        (subscriber_id, subscriber_id, True, "18", "FAMILY-PLAN", "FAMILY-POLICY"),
        (dependent_id, subscriber_id, False, "19", "FAMILY-PLAN", "FAMILY-POLICY"),
    ]


def test_address_change_updates_existing_member_address(postgres_connection, tmp_path):
    edi_member_id = uuid4().hex[:9]
    changed = (
        scenario_file("address_change")
        .read_text(encoding="ascii")
        .replace("111222333", edi_member_id)
        .replace(
            "DTP*348*D8*20250101~",
            "DTP*348*D8*20250101~\nREF*CE*SILVER-PLAN~\nREF*1L*POLICY-01~",
        )
        .replace("SE*14*", "SE*16*")
    )
    initial = (
        changed.replace("INS*Y*18*001", "INS*Y*18*021")
        .replace("HD*001", "HD*021")
        .replace("N3*888 NEW HORIZON WAY~", "N3*12 FIRST ST*APT 3~")
        .replace("N4*DEARBORN*MI*48120~", "N4*BOSTON*MA*02108*US~")
    )
    later = changed.replace("N3*888 NEW HORIZON WAY~\nN4*DEARBORN*MI*48120~\n", "")
    new_address = ("888 NEW HORIZON WAY", None, "DEARBORN", "MI", "48120", None)
    member_ids = set()

    for filename, text, expected in (
        (
            "initial.edi",
            initial,
            ("12 FIRST ST", "APT 3", "BOSTON", "MA", "02108", "US"),
        ),
        ("changed.edi", changed, new_address),
        ("later.edi", later.replace("SE*16*", "SE*14*"), new_address),
    ):
        path = tmp_path / filename
        path.write_text(text, encoding="ascii")
        run_edi834_pipeline(str(path))
        rows = postgres_connection.execute(
            """
            SELECT member_id, address_line_1, address_line_2, city, state_code,
                   postal_code, country_code
            FROM member_data WHERE edi_member_id = %s
            """,
            (edi_member_id,),
        ).fetchall()
        [(member_id, *address)] = rows
        assert tuple(address) == expected
        member_ids.add(member_id)

    assert len(member_ids) == 1


@pytest.mark.parametrize(
    ("rejected_plan", "reason_fragment"),
    [
        ((*END_POLICY_B[:2], END_POLICY_B[3]), "requires both loop 2300"),
        (END_POLICY_B[:3], "requires both loop 2300"),
        ((*END_POLICY_B[:-1], "REF*1L*UNKNOWN~"), "did not match"),
    ],
)
def test_unidentifiable_change_is_quarantined_without_partial_update(
    postgres_connection, enrollment_file, rejected_plan, reason_fragment
):
    member_id, write = enrollment_file
    run_edi834_pipeline(write("initial.edi", POLICY_B))
    path = write("unmatched.edi", END_POLICY_B, rejected_plan)
    run_edi834_pipeline(path)

    rows = postgres_connection.execute(
        """
        SELECT policy_id, coverage_end_date, is_active
        FROM coverage_data JOIN member_data USING (member_id)
        WHERE edi_member_id = %s
        """,
        (member_id,),
    ).fetchall()
    assert rows == [("POLICY-B", None, True)]
    [(source_file, [reason])] = postgres_connection.execute(
        "SELECT source_file, quarantine_reason FROM quarantine_table"
    ).fetchall()
    assert source_file == path
    assert reason_fragment in reason
