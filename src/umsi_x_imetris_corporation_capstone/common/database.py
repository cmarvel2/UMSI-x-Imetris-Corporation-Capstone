import os

import psycopg


def database_connection():
    return psycopg.connect(
        dbname="healthcare_edi",
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def quarantine(source_file: str, reason):
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
                INSERT INTO quarantine_table (
                    source_file, quarantine_reason
                )
                VALUES (%s, %s)
                """,
            (source_file, reason),
        )
