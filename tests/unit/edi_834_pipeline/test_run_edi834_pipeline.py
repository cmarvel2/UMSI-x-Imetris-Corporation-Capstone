import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline import run_edi834_pipeline
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation import (
    validate_edi834,
)

pytestmark = pytest.mark.unit


def test_runner_passes_filepath_and_834_validator_to_ingestion(monkeypatch):
    calls = []
    monkeypatch.setattr(
        run_edi834_pipeline,
        "ingest_edi_files",
        lambda filepath, validator: calls.append((filepath, validator)),
    )

    run_edi834_pipeline.run_edi834_pipeline("source.edi")

    assert calls == [("source.edi", validate_edi834)]
