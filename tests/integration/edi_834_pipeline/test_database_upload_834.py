import os
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from psycopg.errors import CheckViolation, UniqueViolation

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.edi_834_pipeline import (
    database_upload_834,
    run_pipeline_834,
)
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.run_pipeline_834 import (
    process_next_edi834,
    run_edi834_pipeline,
)

pytestmark = pytest.mark.integration

POLICY_A = (
    "HD*021**DEN*STANDARD DENTAL*EMP~",
    "DTP*348*D8*20260101~",
    "REF*CE*PLAN-01~",
    "REF*1L*POLICY-A~",
)
POLICY_B = (*POLICY_A[:-1], "REF*1L*POLICY-B~")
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
        FROM coverage_with_status c JOIN member_data m USING (member_id)
        WHERE m.edi_member_id = %s
        ORDER BY c.plan_id, c.policy_id
    """
    initial = write("enroll.edi", POLICY_A, POLICY_B)
    initial_id, redelivery_id = uuid4(), uuid4()
    run_edi834_pipeline(initial, delivery_id=initial_id)
    run_edi834_pipeline(initial, delivery_id=redelivery_id)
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
    replacement_id = uuid4()
    run_edi834_pipeline(replacement, delivery_id=replacement_id)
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
    bad_format_id, bad_switch_id = uuid4(), uuid4()
    run_edi834_pipeline(bad_format, delivery_id=bad_format_id)
    run_edi834_pipeline(bad_switch, delivery_id=bad_switch_id)

    run_edi834_pipeline(initial, delivery_id=initial_id)

    assert postgres_connection.execute(query, (member_id,)).fetchall() == after_switch
    recorded = postgres_connection.execute(
        """
        SELECT source_file FROM transaction_data
        WHERE source_file = ANY(%s) ORDER BY source_file
        """,
        ([Path(path).name for path in (initial, replacement, bad_format, bad_switch)],),
    ).fetchall()
    assert recorded == [("enroll.edi",), ("enroll.edi",), ("replace-plan.edi",)]
    loaded = {initial_id, redelivery_id, replacement_id}
    checkpoints = postgres_connection.execute(
        "SELECT delivery_id FROM processed_edi_files WHERE delivery_id = ANY(%s)",
        ([*loaded, bad_format_id, bad_switch_id],),
    ).fetchall()
    assert {delivery_id for (delivery_id,) in checkpoints} == loaded | {
        bad_format_id,
        bad_switch_id,
    }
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
        FROM coverage_with_status c
        JOIN member_data m USING (member_id)
        WHERE m.edi_member_id = %s
        ORDER BY c.policy_id
    """
    run_edi834_pipeline(write("initial.edi", POLICY_A, POLICY_B))
    before = postgres_connection.execute(query, (member_id,)).fetchall()
    initial_terms = (date(2026, 1, 1), None, "STANDARD DENTAL", "EMP", True, "DEN")
    assert [row[2:] for row in before] == [
        ("POLICY-A", *initial_terms),
        ("POLICY-B", *initial_terms),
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
               t.isa_control, t.sender_id
        FROM coverage_with_status c
        JOIN member_data m USING (member_id)
        JOIN transaction_data t ON m.transaction_id = t.transaction_id
        WHERE m.edi_member_id = %s
        """,
        (member_id,),
    ).fetchall()
    assert rows == [
        ("CORRECTED DENTAL", "EMP", date(2026, 2, 1), False, "000000010", "IMETRIS")
    ]


def test_source_fields_are_stored_and_optional_profile_survives_maintenance(
    postgres_connection, tmp_path
):
    member = uuid4().hex[:9]
    text = scenario_file("single_new_hire").read_text(encoding="ascii").replace(
        "100200300", member
    )
    employment = "DTP*336*D8*20260101~\n"
    contact = "PER*IP**EM*enrollment@example.test*TE*7345550101~\n"
    birth = "DMG*D8*19920514*F~\n"
    enrollment = tmp_path / "member-details.edi"
    enrollment.write_text(
        text.replace(f"REF*0F*{member}~\n", f"REF*0F*{member}~\n{employment}")
        .replace("N3*123 TECH BLVD~", contact + "N3*123 TECH BLVD~")
        .replace("SE*14*", "SE*16*"),
        encoding="ascii",
    )
    run_edi834_pipeline(str(enrollment))

    assert postgres_connection.execute(
        """
        SELECT receiver_id, group_sender_id, group_receiver_id, file_creation_date,
               file_creation_time, sponsor_name, sponsor_id_qualifier, sponsor_id,
               payer_name, payer_id_qualifier, payer_id
        FROM transaction_data WHERE source_file = %s
        """,
        (str(enrollment),),
    ).fetchall() == [
        (
            "CARRIER", "IMETRIS", "CARRIER", date(2026, 10, 15), "1000",
            "IMETRIS CONSULTING", "FI", "111223344", "NATIONAL HEALTH", "FI", "999887766",
        )
    ]
    query = """
        SELECT maintenance_reason_code, benefit_status_code, employment_status_code,
               employment_start_date, phone_number, birth_date, sex_code
        FROM member_data WHERE edi_member_id = %s
    """
    profile = ("A", "FT", date(2026, 1, 1), "7345550101", date(1992, 5, 14), "F")
    assert postgres_connection.execute(query, (member,)).fetchall() == [("28", *profile)]

    change = tmp_path / "member-change.edi"
    change.write_text(
        text.replace("INS*Y*18*021*28*A***FT~", "INS*Y*18*001**A~")
        .replace(birth, "")
        .replace("HD*021", "HD*001")
        .replace("SE*14*", "SE*13*"),
        encoding="ascii",
    )
    run_edi834_pipeline(str(change))
    assert postgres_connection.execute(query, (member,)).fetchall() == [(None, *profile)]


def test_add_dependent_to_subscribers_existing_policy(postgres_connection, tmp_path):
    text = scenario_file("newborn_addition").read_text(encoding="ascii")
    header, details = text.split("INS*Y*", 1)
    subscriber, details = details.split("INS*N*", 1)
    dependent, trailers = details.split("SE*20*", 1)
    subscriber_id, dependent_id = uuid4().hex[:9], uuid4().hex[:9]
    for filename, member in (
        (
            "subscriber.edi",
            "INS*Y*"
            + subscriber.replace("18*001", "18*021", 1).replace("HD*001", "HD*021"),
        ),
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
        FROM coverage_with_status JOIN member_data USING (member_id)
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
        ((*END_POLICY_B[:2], END_POLICY_B[3]), "Repeated coverage"),
        (END_POLICY_B[:3], "Repeated coverage"),
        ((*END_POLICY_B[:-1], "REF*1L*UNKNOWN~"), "did not match"),
    ],
)
def test_repeated_or_unmatched_change_is_quarantined_without_partial_update(
    postgres_connection, enrollment_file, rejected_plan, reason_fragment
):
    member_id, write = enrollment_file
    run_edi834_pipeline(write("initial.edi", POLICY_B))
    path = write("unmatched.edi", END_POLICY_B, rejected_plan)
    run_edi834_pipeline(path)

    rows = postgres_connection.execute(
        """
        SELECT policy_id, coverage_end_date, is_active
        FROM coverage_with_status JOIN member_data USING (member_id)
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


@pytest.mark.parametrize("conflict", [True, False], ids=["different-people", "same-person"])
def test_repeated_member_additions_require_consistent_identity(
    postgres_connection, tmp_path, conflict
):
    text = scenario_file("qc_anomalies").read_text(encoding="ascii")
    additions, termination = text.split("INS*Y*18*024", 1)
    header, first, second = additions.split("INS*Y*18*021")
    person = uuid4().hex[:9]
    second = second.replace("STANDARD HMO", "SECOND HMO")
    if not conflict:
        second = second.replace("PATEL*ANITA*K", "TAYLOR*ROBERT*E").replace(
            "19940618*F", "19791201*M"
        )
    path = tmp_path / "repeat-member.edi"
    path.write_text(
        f"{header}INS*Y*18*021{first}INS*Y*18*021{second}"
        .replace("999112222", person)
        .replace("MI*4819~", "MI*48190~")
        + "SE*21*" + termination.split("SE*29*", 1)[1],
        encoding="ascii",
    )
    delivery = uuid4()

    run_edi834_pipeline(str(path), delivery_id=delivery)

    records = postgres_connection.execute(
        """
        SELECT edi_member_id, plan_description
        FROM transaction_data JOIN member_data USING (transaction_id)
        JOIN coverage_data USING (member_id)
        WHERE delivery_id = %s ORDER BY plan_description
        """,
        (delivery,),
    ).fetchall()
    rejected = postgres_connection.execute(
        "SELECT quarantine_reason FROM quarantine_table WHERE delivery_id = %s",
        (delivery,),
    ).fetchall()
    if conflict:
        assert records == []
        assert postgres_connection.execute(
            "SELECT count(*) FROM transaction_data WHERE delivery_id = %s", (delivery,)
        ).fetchone() == (0,)
        assert postgres_connection.execute(
            "SELECT count(*) FROM member_data WHERE edi_member_id = %s", (person,)
        ).fetchone() == (0,)
        assert rejected == [(["Conflicting identity details for member records 1 and 2."],)]
    else:
        assert records == [(person, "SECOND HMO"), (person, "STANDARD HMO")]
        assert rejected == []


def test_supplied_family_loads_without_coverage_references(postgres_connection):
    path = scenario_file("clean_family")
    delivery = uuid4()
    run_edi834_pipeline(str(path), delivery_id=delivery)
    rows = postgres_connection.execute(
        """
        SELECT member_id, id_qualifier, id_namespace, coverage_type,
               plan_description, plan_id, policy_id, d.source_file
        FROM member_data JOIN coverage_data USING (member_id)
        JOIN transaction_data t USING (transaction_id)
        JOIN processed_edi_files d USING (delivery_id)
        WHERE d.delivery_id = %s
        """,
        (delivery,),
    ).fetchall()
    assert len(rows) == 6
    assert len({r[0] for r in rows}) == 3
    assert all(isinstance(r[0], UUID) for r in rows)
    assert {r[1:] for r in rows} == {
        ("34", "US-SSA", line, description, None, None, str(path.resolve()))
        for line, description in [
            ("DEN", "DELTA DENTAL ADVANTAGE"),
            ("HLT", "PREMIER PPO 250"),
        ]
    }
    with pytest.raises(UniqueViolation), postgres_connection.transaction():
        postgres_connection.execute(
            """INSERT INTO coverage_data(member_id, coverage_type, plan_description)
               VALUES (%s,%s,%s)""",
            (rows[0][0], rows[0][3], rows[0][4]),
        )


def test_partial_reference_requires_one_target(postgres_connection, enrollment_file):
    member, write = enrollment_file
    # Two dental plans share one policy. Their descriptions distinguish additions.
    first = (POLICY_A[0], POLICY_A[1], POLICY_A[3])
    second = (first[0].replace("STANDARD", "PREMIUM"), *first[1:])
    run_edi834_pipeline(write("partial.edi", first, second))
    termination = (*END_POLICY_B[:2], POLICY_A[3])
    ambiguous = write("ambiguous.edi", termination)
    run_edi834_pipeline(ambiguous)
    assert (
        "exactly one"
        in postgres_connection.execute(
            "SELECT quarantine_reason[1] FROM quarantine_table WHERE source_file=%s",
            (ambiguous,),
        ).fetchone()[0]
    )
    named = (termination[0].replace("DEN~", "DEN*PREMIUM DENTAL~"), *termination[1:])
    run_edi834_pipeline(write("one.edi", named))
    rows = postgres_connection.execute(
        """SELECT plan_id, policy_id, plan_description, coverage_end_date FROM coverage_data
           JOIN member_data USING(member_id) WHERE edi_member_id=%s ORDER BY plan_description""",
        (member,),
    ).fetchall()
    assert rows == [
        (None, "POLICY-A", "PREMIUM DENTAL", date(2026, 2, 1)),
        (None, "POLICY-A", "STANDARD DENTAL", None),
    ]


def test_keys_can_be_filled_without_replacing_coverage(
    postgres_connection, enrollment_file
):
    member, write = enrollment_file
    run_edi834_pipeline(write("no-refs.edi", POLICY_A[:2]))
    query = """SELECT coverage_id,plan_id,policy_id FROM coverage_data
               JOIN member_data USING(member_id) WHERE edi_member_id=%s"""
    ((coverage_id, plan, policy),) = postgres_connection.execute(
        query, (member,)
    ).fetchall()
    assert (plan, policy) == (None, None)
    run_edi834_pipeline(write("ce-only.edi", POLICY_A[:3]))
    assert postgres_connection.execute(query, (member,)).fetchall() == [
        (coverage_id, "PLAN-01", None)
    ]
    run_edi834_pipeline(write("both.edi", POLICY_A))
    assert postgres_connection.execute(query, (member,)).fetchall() == [
        (coverage_id, "PLAN-01", "POLICY-A")
    ]


def test_interval_enforced_after_partial_update(postgres_connection, enrollment_file):
    member, write = enrollment_file
    run_edi834_pipeline(write("valid.edi", POLICY_B))
    bad_end = (END_POLICY_B[0], "DTP*349*D8*20251231~", *END_POLICY_B[2:])
    path = write("invalid-interval.edi", bad_end)
    run_edi834_pipeline(path)
    assert postgres_connection.execute(
        "SELECT quarantine_reason FROM quarantine_table WHERE source_file=%s", (path,)
    ).fetchone() == (["Coverage end date precedes coverage start date."],)
    coverage_id, start, end = postgres_connection.execute(
        """SELECT coverage_id,coverage_start_date,coverage_end_date FROM coverage_data
           JOIN member_data USING(member_id) WHERE edi_member_id=%s""",
        (member,),
    ).fetchone()
    assert (start, end) == (date(2026, 1, 1), None)
    with (
        pytest.raises(CheckViolation, match="coverage_interval"),
        postgres_connection.transaction(),
    ):
        postgres_connection.execute(
            "UPDATE coverage_data SET coverage_end_date=coverage_start_date-1 WHERE coverage_id=%s",
            (coverage_id,),
        )
    for dates, expected in [
        ("CURRENT_DATE+1,NULL", False),
        ("CURRENT_DATE,CURRENT_DATE", True),
        ("NULL,CURRENT_DATE-1", False),
        ("NULL,NULL", None),
    ]:
        postgres_connection.execute(
            f"UPDATE coverage_data SET (coverage_start_date,coverage_end_date)=({dates}) WHERE coverage_id=%s",
            (coverage_id,),
        )
        assert postgres_connection.execute(
            "SELECT is_active FROM coverage_with_status WHERE coverage_id=%s",
            (coverage_id,),
        ).fetchone() == (expected,)


def test_refresh_coverage_status_uses_the_utc_day(postgres_connection, enrollment_file):
    member, write = enrollment_file
    run_edi834_pipeline(write("enroll.edi"))
    (member_id,) = postgres_connection.execute(
        "SELECT member_id FROM member_data WHERE edi_member_id = %s", (member,)
    ).fetchone()
    # Pick a session time zone whose local date differs from UTC at execution.
    postgres_connection.execute("""
        SELECT set_config('TimeZone',
            CASE WHEN (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::time < TIME '12:00'
                THEN 'Etc/GMT+12' ELSE 'Pacific/Kiritimati' END, true)
    """)
    today, local_day = postgres_connection.execute(
        "SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date, CURRENT_DATE"
    ).fetchone()
    assert local_day != today
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)
    with postgres_connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO coverage_data (
                member_id, plan_id, policy_id, coverage_start_date, coverage_end_date, status
            ) VALUES (%s, %s, 'policy', %s, %s, %s)
            """,
            [
                (member_id, "starts-today", today, None, "INACTIVE"),
                (member_id, "ends-today", yesterday, today, None),
                (member_id, "expired", yesterday, yesterday, "ACTIVE"),
                (member_id, "future", tomorrow, None, "ACTIVE"),
                (member_id, "unknown-start", None, None, None),
            ],
        )

    database_upload_834.refresh_coverage_status()

    assert dict(postgres_connection.execute(
        "SELECT plan_id, status FROM coverage_data WHERE member_id = %s", (member_id,)
    ).fetchall()) == {
        "starts-today": "ACTIVE",
        "ends-today": "ACTIVE",
        "expired": "INACTIVE",
        "future": None,
        "unknown-start": None,
    }


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("****2~", "****2~", None),
        ("****2~", "****4~", "BGN08"),
        ("****2~", "****RX~", "BGN08"),
        ("***34*100200300", "***ZZ*100200300", "NM108='ZZ'"),
    ],
)
def test_poll_skips_completed_deliveries_before_reprocessing(
    postgres_connection, tmp_path, monkeypatch, old, new, reason
):
    text = scenario_file("single_new_hire").read_text()
    assert old in text
    payload = text.replace(old, new).encode("ascii")
    path = tmp_path / "incoming" / "edi_834" / "input.edi"
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    os.utime(path, (100, 100))
    process_next_edi834(tmp_path)
    ((delivery,),) = postgres_connection.execute(
        "SELECT delivery_id FROM processed_edi_files WHERE source_file = %s", (str(path),)
    ).fetchall()
    assert postgres_connection.execute(
        "SELECT count(*) FROM transaction_data WHERE delivery_id=%s", (delivery,)
    ).fetchone() == (1 if reason is None else 0,)
    quarantined = postgres_connection.execute(
        "SELECT source_file, quarantine_reason FROM quarantine_table WHERE delivery_id = %s",
        (delivery,),
    ).fetchall()
    if reason is None:
        assert quarantined == []
    else:
        ((stored_path, reasons),) = quarantined
        assert Path(stored_path) == path
        assert reason in reasons[0]

    def unexpected_processing(*args, **kwargs):
        pytest.fail("A completed delivery was sent to the pipeline again")

    monkeypatch.setattr(run_pipeline_834, "run_edi834_pipeline", unexpected_processing)
    process_next_edi834(tmp_path)
    assert path.read_bytes() == payload
    assert list(tmp_path.iterdir()) == [tmp_path / "incoming"]


@pytest.mark.parametrize(
    ("scenario", "person", "plan", "expected"),
    [
        (
            "employee_termination",
            "300400500",
            "GOLD PPO",
            [("300400500", "024", date(2026, 10, 31))],
        ),
        ("address_change", "111222333", "SILVER HMO", [("111222333", "001", None)]),
        (
            "newborn_addition",
            "444555666",
            "FAMILY PPO",
            [("444555666", "001", None), ("444555667", "021", None)],
        ),
    ],
)
def test_supplied_maintenance_against_existing_plan(
    postgres_connection, tmp_path, scenario, person, plan, expected
):
    seed = tmp_path / "seed.edi"
    seed.write_text(
        scenario_file("single_new_hire")
        .read_text()
        .replace("100200300", person)
        .replace("GOLD PPO", plan)
        .replace("20261101", "20240101"),
        encoding="ascii",
    )
    run_edi834_pipeline(str(seed))
    delivery = uuid4()
    run_edi834_pipeline(str(scenario_file(scenario)), delivery_id=delivery)
    assert (
        postgres_connection.execute(
            """SELECT edi_member_id,c.maintenance_type,coverage_end_date
           FROM member_data JOIN coverage_data c USING(member_id)
           JOIN transaction_data USING(transaction_id)
           WHERE delivery_id=%s AND plan_description=%s ORDER BY edi_member_id""",
            (delivery, plan),
        ).fetchall()
        == expected
    )


def test_unmatched_member_only_change_is_rejected(postgres_connection, tmp_path):
    person = uuid4().hex[:9]
    text = scenario_file("address_change").read_text().replace("111222333", person)
    path = tmp_path / "member-only.edi"
    path.write_text(
        text[: text.index("HD*")]
        + text[text.index("SE*") :].replace("SE*14*", "SE*12*")
    )
    delivery = uuid4()
    run_edi834_pipeline(str(path), delivery_id=delivery)
    assert postgres_connection.execute(
        "SELECT count(*) FROM member_data WHERE edi_member_id=%s", (person,)
    ).fetchone() == (0,)
    assert (
        "Member did not match"
        in postgres_connection.execute(
            "SELECT quarantine_reason[1] FROM quarantine_table WHERE source_file=%s",
            (str(path),),
        ).fetchone()[0]
    )

    seed = tmp_path / "subsequent-enrollment.edi"
    seed.write_text(
        scenario_file("single_new_hire").read_text().replace("100200300", person)
    )
    run_edi834_pipeline(str(seed))
    run_edi834_pipeline(str(path), delivery_id=delivery)
    assert postgres_connection.execute(
        "SELECT maintenance_type, address_line_1 FROM member_data WHERE edi_member_id=%s",
        (person,),
    ).fetchone() == ("021", "123 TECH BLVD")
    assert postgres_connection.execute(
        "SELECT count(*) FROM quarantine_table WHERE delivery_id=%s", (delivery,)
    ).fetchone() == (1,)
