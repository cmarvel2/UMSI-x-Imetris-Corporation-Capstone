import os
from uuid import UUID

import psycopg


def database_connection():
    return psycopg.connect(
        dbname="healthcare_edi",
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def completed_deliveries(delivery_ids: list[UUID]) -> set[UUID]:
    with database_connection() as connection:
        rows = connection.execute(
            "SELECT delivery_id FROM processed_edi_files WHERE delivery_id = ANY(%s)",
            (delivery_ids,),
        )
        return {delivery_id for (delivery_id,) in rows}


def claim_delivery(cursor, delivery_id: UUID | None, source_file: str | None) -> bool:
    if delivery_id is None:
        return True
    return cursor.execute(
        """
        INSERT INTO processed_edi_files (delivery_id, source_file) VALUES (%s, %s)
        ON CONFLICT (delivery_id) DO NOTHING
        """,
        (delivery_id, source_file),
    ).rowcount == 1


def quarantine(
    source_file: str, reason: list[str], *, delivery_id: UUID | None = None
) -> None:
    with database_connection() as conn, conn.cursor() as cur:
        if not claim_delivery(cur, delivery_id, source_file):
            return
        cur.execute(
            """
                INSERT INTO quarantine_table (
                    source_file, quarantine_reason, delivery_id
                )
                VALUES (%s, %s, %s)
                """,
            (source_file, reason, delivery_id),
        )
