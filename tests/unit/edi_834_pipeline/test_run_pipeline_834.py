import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("outcome", ["accepted", "rejected", "transform_failed"])
def test_runner_uploads_only_successful_transformations(monkeypatch, outcome):
    from umsi_x_imetris_corporation_capstone.edi_834_pipeline import run_pipeline_834

    requested_path = "incoming/source.edi"
    returned_path = "archive/source.edi"
    document = {"source_file": "source.edi", "data": {}}
    ingested = []
    transformed = []
    uploaded = []
    rows = ([{"edi_member_id": "MEMBER1"}], [{"transaction_index": 1}], [])

    def ingest(filepath, validator):
        ingested.append((filepath, validator))
        return (None, None) if outcome == "rejected" else (returned_path, document)

    def transform(filepath, data):
        transformed.append((filepath, data))
        return rows if outcome == "accepted" else None

    monkeypatch.setattr(run_pipeline_834, "ingest_edi_files", ingest)
    monkeypatch.setattr(
        run_pipeline_834,
        "transform_edi834_files",
        transform,
    )
    monkeypatch.setattr(
        run_pipeline_834, "upload_edi834", lambda *args: uploaded.append(args)
    )

    run_pipeline_834.run_edi834_pipeline(requested_path)

    assert ingested == [(requested_path, validate_edi834)]
    assert transformed == ([] if outcome == "rejected" else [(returned_path, document)])
    assert uploaded == ([rows] if outcome == "accepted" else [])
