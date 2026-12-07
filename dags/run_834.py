from datetime import UTC, datetime
from pathlib import Path

from airflow.sdk import dag, task

from umsi_x_imetris_corporation_capstone.edi_834_pipeline.run_pipeline_834 import (
    process_next_edi834,
)

LAKE = Path("/opt/airflow/local_data_lake")


@dag(
    dag_id="run_834",
    schedule="* * * * *",
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
)
def run_834():
    @task(retries=0)
    def process_file():
        process_next_edi834(LAKE)

    process_file()


run_834()
