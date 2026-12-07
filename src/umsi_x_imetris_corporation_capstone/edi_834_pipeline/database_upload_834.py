from contextlib import ExitStack
from itertools import batched

from psycopg import Cursor

from umsi_x_imetris_corporation_capstone.common import database

_COVERAGE_BATCH_SIZE = 512
_INSERT_COVERAGE = """
    INSERT INTO coverage_data (
        member_id, plan_id, policy_id, maintenance_type,
        coverage_type, plan_description, coverage_tier, coverage_start_date,
        coverage_end_date, is_active
    ) VALUES (
        %(member_id)s, %(plan_id)s, %(policy_id)s,
        %(maintenance_type)s, %(coverage_type)s, %(plan_description)s, %(coverage_tier)s,
        %(coverage_start_date)s, %(coverage_end_date)s,
        COALESCE(%(coverage_end_date)s::date, 'infinity'::date) >= CURRENT_DATE
    )
    ON CONFLICT (member_id, plan_id, policy_id)
    DO UPDATE SET
        maintenance_type = EXCLUDED.maintenance_type,
        coverage_type = EXCLUDED.coverage_type,
        plan_description = COALESCE(EXCLUDED.plan_description, coverage_data.plan_description),
        coverage_tier = COALESCE(EXCLUDED.coverage_tier, coverage_data.coverage_tier),
        coverage_start_date = COALESCE(EXCLUDED.coverage_start_date, coverage_data.coverage_start_date),
        coverage_end_date = COALESCE(EXCLUDED.coverage_end_date, coverage_data.coverage_end_date),
        is_active = COALESCE(
            EXCLUDED.coverage_end_date, coverage_data.coverage_end_date, 'infinity'::date
        ) >= CURRENT_DATE
"""
_UPDATE_COVERAGE = """
    UPDATE coverage_data
    SET maintenance_type = %(maintenance_type)s,
        coverage_type = %(coverage_type)s,
        plan_description = COALESCE(%(plan_description)s, plan_description),
        coverage_tier = COALESCE(%(coverage_tier)s, coverage_tier),
        coverage_start_date = COALESCE(%(coverage_start_date)s, coverage_start_date),
        coverage_end_date = CASE
            WHEN %(maintenance_type)s = '025' THEN %(coverage_end_date)s::date
            ELSE COALESCE(%(coverage_end_date)s::date, coverage_end_date)
        END,
        is_active = CASE
            WHEN %(maintenance_type)s = '025' THEN
                COALESCE(%(coverage_end_date)s::date, 'infinity'::date) >= CURRENT_DATE
            ELSE COALESCE(%(coverage_end_date)s::date, coverage_end_date, 'infinity'::date)
                >= CURRENT_DATE
        END
    WHERE member_id = %(member_id)s
      AND plan_id = %(plan_id)s
      AND policy_id = %(policy_id)s
"""


class EnrollmentMatchError(ValueError):
    """An enrollment change could not be applied to a specific plan."""


def insert_transactions(cursor: Cursor, rows: list[dict]) -> dict[int, int]:
    if not rows:
        return {}

    cursor.executemany(
        """
        INSERT INTO transaction_data (
            transaction_index, source_file, isa_control, gs_control, st_control,
            batch_reference, file_effective_date
        ) VALUES (
            %(transaction_index)s, %(source_file)s, %(isa_control)s, %(gs_control)s,
            %(st_control)s, %(batch_reference)s, %(file_effective_date)s
        )
        RETURNING transaction_id
        """,
        rows,
        returning=True,
    )
    return {
        row["transaction_index"]: result.fetchone()[0]
        for row, result in zip(rows, cursor.results(), strict=True)
    }


def upsert_members(
    cursor: Cursor, rows: list[dict], transaction_ids: dict[int, int]
) -> dict[str, int]:
    if not rows:
        return {}

    optional_address = dict.fromkeys(
        (
            "address_line_1",
            "address_line_2",
            "city",
            "state_code",
            "postal_code",
            "country_code",
        )
    )
    cursor.executemany(
        """
        INSERT INTO member_data (
            transaction_id, subscriber_id, edi_member_id, first_name, last_name, is_subscriber,
            relationship_code, maintenance_type, address_line_1, address_line_2,
            city, state_code, postal_code, country_code
        ) VALUES (
            %(transaction_id)s, %(subscriber_id)s, %(edi_member_id)s,
            %(first_name)s, %(last_name)s, %(is_subscriber)s,
            %(relationship_code)s, %(maintenance_type)s, %(address_line_1)s,
            %(address_line_2)s, %(city)s, %(state_code)s, %(postal_code)s, %(country_code)s
        )
        ON CONFLICT (edi_member_id)
        DO UPDATE SET
            transaction_id = EXCLUDED.transaction_id,
            subscriber_id = COALESCE(NULLIF(EXCLUDED.subscriber_id, ''), member_data.subscriber_id),
            first_name = COALESCE(NULLIF(EXCLUDED.first_name, ''), member_data.first_name),
            last_name = COALESCE(NULLIF(EXCLUDED.last_name, ''), member_data.last_name),
            is_subscriber = EXCLUDED.is_subscriber,
            relationship_code = EXCLUDED.relationship_code,
            maintenance_type = EXCLUDED.maintenance_type,
            address_line_1 = COALESCE(EXCLUDED.address_line_1, member_data.address_line_1),
            address_line_2 = CASE WHEN EXCLUDED.address_line_1 IS NULL
                THEN member_data.address_line_2 ELSE EXCLUDED.address_line_2 END,
            city = COALESCE(EXCLUDED.city, member_data.city),
            state_code = CASE WHEN EXCLUDED.city IS NULL
                THEN member_data.state_code ELSE EXCLUDED.state_code END,
            postal_code = CASE WHEN EXCLUDED.city IS NULL
                THEN member_data.postal_code ELSE EXCLUDED.postal_code END,
            country_code = CASE WHEN EXCLUDED.city IS NULL
                THEN member_data.country_code ELSE EXCLUDED.country_code END
        RETURNING member_id
        """,
        (
            {
                **optional_address,
                **row,
                "transaction_id": transaction_ids[row["transaction_index"]],
            }
            for row in rows
        ),
        returning=True,
    )
    return {
        row["edi_member_id"]: result.fetchone()[0]
        for row, result in zip(rows, cursor.results(), strict=True)
    }


def upsert_coverages(
    cursor: Cursor,
    rows: list[dict],
    member_ids: dict[str, int],
) -> None:
    if not rows:
        return

    connection = cursor.connection
    with connection.pipeline() as pipeline:
        for batch in batched(rows, _COVERAGE_BATCH_SIZE):
            with ExitStack() as pending:
                results = []
                for row in batch:
                    statement = (
                        _INSERT_COVERAGE
                        if row["maintenance_type"] == "021"
                        else _UPDATE_COVERAGE
                    )
                    result = pending.enter_context(connection.cursor())
                    result.execute(
                        statement,
                        {
                            **row,
                            "member_id": member_ids[row["edi_member_id"]],
                        },
                    )
                    results.append(result)

                # Each cursor keeps its own rowcount until PostgreSQL replies.
                pipeline.sync()
                if any(result.rowcount != 1 for result in results):
                    raise EnrollmentMatchError(
                        "Coverage change did not match one existing enrollment with those plan and policy references."
                    )


def upload_edi834(
    members: list[dict], transactions: list[dict], coverages: list[dict]
) -> None:
    """Apply one feed's enrollment changes in a single database transaction."""
    for member in members:
        if not member["edi_member_id"]:
            raise EnrollmentMatchError("Member is missing an NM109 identifier.")
    coverage_keys = set()
    for coverage in coverages:
        if not coverage["plan_id"] or not coverage["policy_id"]:
            raise EnrollmentMatchError(
                "Coverage requires both loop 2300 REF*CE and REF*1L identifiers."
            )
        key = (
            coverage["transaction_index"],
            coverage["edi_member_id"],
            coverage["plan_id"],
            coverage["policy_id"],
        )
        if key in coverage_keys:
            raise EnrollmentMatchError(
                "A member has repeated plan and policy references in one transaction."
            )
        coverage_keys.add(key)
        action = coverage["maintenance_type"]
        if action not in {"001", "021", "024", "025"}:
            raise EnrollmentMatchError(
                f"Coverage maintenance type {action} is unsupported."
            )
        if action == "024" and coverage["coverage_end_date"] is None:
            raise EnrollmentMatchError(
                "Coverage termination is missing a DTP*349 end date."
            )

    with database.database_connection() as connection, connection.cursor() as cursor:
        transaction_ids = insert_transactions(cursor, transactions)
        member_ids = upsert_members(cursor, members, transaction_ids)
        upsert_coverages(cursor, coverages, member_ids)
