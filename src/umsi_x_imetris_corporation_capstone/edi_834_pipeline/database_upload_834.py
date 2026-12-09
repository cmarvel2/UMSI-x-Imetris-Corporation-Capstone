from itertools import batched
from uuid import UUID

from psycopg import Cursor
from psycopg.errors import CheckViolation, UniqueViolation

from umsi_x_imetris_corporation_capstone.common import database

_COVERAGE_BATCH_SIZE = 512
_SUPPORTED_MAINTENANCE = {"001", "021", "024", "025"}
_MERGE_COVERAGE = """
    MERGE INTO coverage_data c
    USING (SELECT %(member_id)s::uuid AS member_id, %(plan_id)s::text AS plan_id,
                  %(policy_id)s::text AS policy_id, %(coverage_type)s::text AS line,
                  %(plan_description)s::text AS description, %(coverage_tier)s::text AS tier,
                  %(maintenance_type)s::text AS action, %(coverage_start_date)s::date AS starts,
                  %(coverage_end_date)s::date AS ends) s
    ON c.member_id = s.member_id
       AND (c.plan_id IS NULL OR s.plan_id IS NULL OR c.plan_id = s.plan_id)
       AND (c.policy_id IS NULL OR s.policy_id IS NULL OR c.policy_id = s.policy_id)
       AND CASE
           WHEN c.plan_id = s.plan_id AND c.policy_id = s.policy_id THEN TRUE
           ELSE c.coverage_type = s.line AND CASE
               WHEN s.description IS NOT NULL THEN c.plan_description = s.description
               ELSE (s.plan_id IS NULL OR c.plan_id = s.plan_id)
                    AND (s.policy_id IS NULL OR c.policy_id = s.policy_id)
           END
       END
    WHEN MATCHED THEN UPDATE SET
        plan_id = COALESCE(s.plan_id, c.plan_id), policy_id = COALESCE(s.policy_id, c.policy_id),
        maintenance_type = s.action, coverage_type = s.line,
        plan_description = COALESCE(s.description, c.plan_description),
        coverage_tier = COALESCE(s.tier, c.coverage_tier),
        coverage_start_date = COALESCE(s.starts, c.coverage_start_date),
        coverage_end_date = CASE WHEN s.action = '025' THEN s.ends
                                 ELSE COALESCE(s.ends, c.coverage_end_date) END
    WHEN NOT MATCHED AND s.action = '021' THEN INSERT
        (member_id, plan_id, policy_id, maintenance_type, coverage_type, plan_description,
         coverage_tier, coverage_start_date, coverage_end_date)
    VALUES (s.member_id, s.plan_id, s.policy_id, s.action, s.line, s.description,
            s.tier, s.starts, s.ends)
    RETURNING c.coverage_id
"""


class EnrollmentMatchError(ValueError):
    """An enrollment change could not be applied to a specific plan."""


def refresh_coverage_status() -> None:
    status = """
        CASE
            WHEN coverage_end_date < utc.today THEN 'INACTIVE'
            WHEN coverage_start_date <= utc.today THEN 'ACTIVE'
        END
    """
    with database.database_connection() as connection:
        connection.execute(f"""
            UPDATE coverage_data
            SET status = {status}
            FROM (SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date AS today) AS utc
            WHERE status IS DISTINCT FROM {status}
        """)


def insert_transactions(
    cursor: Cursor, rows: list[dict], delivery_id: UUID | None = None
) -> dict[int, int]:
    if not rows:
        return {}

    cursor.executemany(
        """
        INSERT INTO transaction_data (
            transaction_index, source_file, isa_control, sender_id, receiver_id, gs_control,
            group_sender_id, group_receiver_id, st_control, batch_reference, file_creation_date,
            file_creation_time, file_effective_date, sponsor_name, sponsor_id_qualifier,
            sponsor_id, payer_name, payer_id_qualifier, payer_id, delivery_id
        ) VALUES (
            %(transaction_index)s, %(source_file)s, %(isa_control)s, %(sender_id)s,
            %(receiver_id)s, %(gs_control)s, %(group_sender_id)s, %(group_receiver_id)s,
            %(st_control)s, %(batch_reference)s, %(file_creation_date)s,
            %(file_creation_time)s, %(file_effective_date)s, %(sponsor_name)s,
            %(sponsor_id_qualifier)s, %(sponsor_id)s, %(payer_name)s, %(payer_id_qualifier)s,
            %(payer_id)s, %(delivery_id)s
        )
        RETURNING transaction_id
        """,
        ({**row, "delivery_id": delivery_id} for row in rows),
        returning=True,
    )
    return {
        row["transaction_index"]: result.fetchone()[0]
        for row, result in zip(rows, cursor.results(), strict=True)
    }


def upsert_members(
    cursor: Cursor, rows: list[dict], transaction_ids: dict[int, int]
) -> dict[str, UUID]:
    if not rows:
        return {}

    optional_fields = dict.fromkeys(
        (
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
        )
    )
    cursor.executemany(
        """
        INSERT INTO member_data (
            transaction_id, subscriber_id, edi_member_id, first_name, last_name, is_subscriber,
            relationship_code, maintenance_type, address_line_1, address_line_2,
            city, state_code, postal_code, country_code, maintenance_reason_code,
            benefit_status_code, employment_status_code, employment_start_date,
            phone_number, birth_date, sex_code, id_qualifier, id_namespace
        ) SELECT
            %(transaction_id)s, %(subscriber_id)s, %(edi_member_id)s,
            %(first_name)s, %(last_name)s, %(is_subscriber)s,
            %(relationship_code)s, %(maintenance_type)s, %(address_line_1)s,
            %(address_line_2)s, %(city)s, %(state_code)s, %(postal_code)s, %(country_code)s,
            %(maintenance_reason_code)s, %(benefit_status_code)s, %(employment_status_code)s,
            %(employment_start_date)s, %(phone_number)s, %(birth_date)s, %(sex_code)s,
            %(id_qualifier)s, 'US-SSA'
        WHERE NOT EXISTS (
            SELECT 1 FROM member_data WHERE edi_member_id = %(edi_member_id)s AND id_namespace IS NULL
        )
        AND (%(maintenance_type)s = '021' OR EXISTS (
            SELECT 1 FROM member_data WHERE edi_member_id = %(edi_member_id)s
              AND id_qualifier = %(id_qualifier)s AND id_namespace = 'US-SSA'
        ))
        ON CONFLICT ON CONSTRAINT member_external_key
        DO UPDATE SET
            transaction_id = EXCLUDED.transaction_id,
            subscriber_id = COALESCE(NULLIF(EXCLUDED.subscriber_id, ''), member_data.subscriber_id),
            first_name = COALESCE(NULLIF(EXCLUDED.first_name, ''), member_data.first_name),
            last_name = COALESCE(NULLIF(EXCLUDED.last_name, ''), member_data.last_name),
            is_subscriber = EXCLUDED.is_subscriber,
            relationship_code = EXCLUDED.relationship_code,
            maintenance_type = EXCLUDED.maintenance_type,
            maintenance_reason_code = EXCLUDED.maintenance_reason_code,
            benefit_status_code = COALESCE(EXCLUDED.benefit_status_code, member_data.benefit_status_code),
            employment_status_code = COALESCE(EXCLUDED.employment_status_code, member_data.employment_status_code),
            employment_start_date = COALESCE(EXCLUDED.employment_start_date, member_data.employment_start_date),
            phone_number = COALESCE(EXCLUDED.phone_number, member_data.phone_number),
            birth_date = COALESCE(EXCLUDED.birth_date, member_data.birth_date),
            sex_code = COALESCE(EXCLUDED.sex_code, member_data.sex_code),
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
                **optional_fields,
                **row,
                "transaction_id": transaction_ids[row["transaction_index"]],
            }
            for row in rows
        ),
        returning=True,
    )
    member_ids = {}
    for row, result in zip(rows, cursor.results(), strict=True):
        match = result.fetchone()
        if match is None:
            raise EnrollmentMatchError(
                "Member did not match a known identity, or its legacy namespace is unresolved."
            )
        member_ids[row["edi_member_id"]] = match[0]
    return member_ids


def upsert_coverages(
    cursor: Cursor,
    rows: list[dict],
    member_ids: dict[str, UUID],
) -> None:
    seen = set()
    # Each change can depend on earlier changes. Bound the buffered results
    # without combining statements or changing their order.
    for batch in batched(rows, _COVERAGE_BATCH_SIZE):
        cursor.executemany(
            _MERGE_COVERAGE,
            ({**row, "member_id": member_ids[row["edi_member_id"]]} for row in batch),
            returning=True,
        )
        for row, result in zip(batch, cursor.results(), strict=True):
            if result.rowcount != 1:
                raise EnrollmentMatchError(
                    "Coverage did not match exactly one enrollment."
                )
            key = (row["transaction_index"], result.fetchone()[0])
            if key in seen:
                raise EnrollmentMatchError("Repeated coverage in one transaction.")
            seen.add(key)


def upload_edi834(
    members: list[dict],
    transactions: list[dict],
    coverages: list[dict],
    *,
    delivery_id: UUID | None = None,
    source_file: str | None = None,
) -> None:
    """Apply one feed's enrollment changes in a single database transaction."""
    addition_identities = {}
    for position, member in enumerate(members, 1):
        member_id = member["edi_member_id"]
        if not member_id:
            raise EnrollmentMatchError("Member is missing an NM109 identifier.")
        if member["id_qualifier"] != "34":
            raise EnrollmentMatchError(
                f"No assigning namespace is defined for NM108={member['id_qualifier']!r}."
            )
        if member["maintenance_type"] not in _SUPPORTED_MAINTENANCE:
            raise EnrollmentMatchError(
                f"Unsupported member maintenance type {member['maintenance_type']}."
            )
        if member["maintenance_type"] != "021":
            continue

        # All supported member IDs share qualifier 34 and the US-SSA namespace.
        identity = addition_identities.setdefault(member_id, {})
        identity_details = (
            ("first_name", (member.get("first_name") or "").strip().casefold()),
            ("last_name", (member.get("last_name") or "").strip().casefold()),
            ("birth_date", member.get("birth_date")),
        )
        for field, value in identity_details:
            if not value:
                continue
            previous, previous_position = identity.setdefault(field, (value, position))
            if previous != value:
                raise EnrollmentMatchError(
                    f"Conflicting identity details for member records {previous_position} and {position}."
                )

    for coverage in coverages:
        action = coverage["maintenance_type"]
        if action == "021" and not (
            coverage["plan_description"]
            or (coverage["plan_id"] and coverage["policy_id"])
        ):
            raise EnrollmentMatchError(
                "Coverage addition without both references requires a plan description."
            )
        if action not in _SUPPORTED_MAINTENANCE:
            raise EnrollmentMatchError(
                f"Coverage maintenance type {action} is unsupported."
            )
        if action == "024" and coverage["coverage_end_date"] is None:
            raise EnrollmentMatchError(
                "Coverage termination is missing a DTP*349 end date."
            )

    with database.database_connection() as connection, connection.cursor() as cursor:
        if not database.claim_delivery(cursor, delivery_id, source_file):
            return

        transaction_ids = insert_transactions(cursor, transactions, delivery_id)
        member_ids = upsert_members(cursor, members, transaction_ids)
        try:
            upsert_coverages(cursor, coverages, member_ids)
        except CheckViolation as exc:
            if exc.diag.constraint_name != "coverage_interval":
                raise
            raise EnrollmentMatchError(
                "Coverage end date precedes coverage start date."
            ) from exc
        except UniqueViolation as exc:
            if exc.diag.constraint_name != "coverage_identity_key":
                raise
            raise EnrollmentMatchError(
                "Coverage identity matches multiple enrollments."
            ) from exc
