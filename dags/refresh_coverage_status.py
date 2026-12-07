from datetime import UTC, datetime

from airflow.sdk import dag, task

from umsi_x_imetris_corporation_capstone.edi_834_pipeline import database_upload_834


@dag(
    dag_id="refresh_coverage_status",
    schedule="0 0 * * *",
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
)
def refresh_coverage_status():
    @task
    def update_status():
        database_upload_834.refresh_coverage_status()

    update_status()


refresh_coverage_status()
