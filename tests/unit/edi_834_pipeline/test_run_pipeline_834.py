import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.unit


def test_runner_passes_filepath_and_834_validator_to_ingestion(monkeypatch):
    from umsi_x_imetris_corporation_capstone.edi_834_pipeline import run_pipeline_834

    calls = []
    monkeypatch.setattr(
        run_pipeline_834,
        "ingest_edi_files",
        lambda filepath, validator: calls.append((filepath, validator)),
    )

    run_pipeline_834.run_edi834_pipeline("source.edi")

    assert calls == [("source.edi", validate_edi834)]
