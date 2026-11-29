import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("accepted", [True, False], ids=["accepted", "rejected"])
def test_runner_transforms_only_accepted_ingestion_results(monkeypatch, accepted):
    from umsi_x_imetris_corporation_capstone.edi_834_pipeline import run_pipeline_834

    requested_path = "incoming/source.edi"
    returned_path = "archive/source.edi"
    document = {"source_file": "source.edi", "data": {}}
    ingested = []
    transformed = []

    def ingest(filepath, validator):
        ingested.append((filepath, validator))
        return (returned_path, document) if accepted else (None, None)

    monkeypatch.setattr(run_pipeline_834, "ingest_edi_files", ingest)
    monkeypatch.setattr(
        run_pipeline_834,
        "transform_edi834_files",
        lambda filepath, data: transformed.append((filepath, data)),
    )

    run_pipeline_834.run_edi834_pipeline(requested_path)

    assert ingested == [(requested_path, validate_edi834)]
    assert transformed == ([(returned_path, document)] if accepted else [])
