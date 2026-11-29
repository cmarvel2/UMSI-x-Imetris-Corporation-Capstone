import json

import pytest

from umsi_x_imetris_corporation_capstone.common import edi_parser

pytestmark = pytest.mark.unit


def test_error_messages_preserves_order_and_repeats_without_raw_values():
    report = {
        "errors": [
            {"err_str": ""},
            {"err_str": None},
            {"err_str": "Envelope mismatch", "err_val": "private value"},
        ],
        "groups": [
            {"err_str": "Invalid date"},
            {"elements": [{"err_str": "Invalid date"}]},
        ],
        "metadata": [None, 834, "not an error message"],
    }

    assert list(edi_parser.error_messages(report)) == [
        "Envelope mismatch",
        "Invalid date",
        "Invalid date",
    ]


def test_validate_x12_passes_text_to_pyx12(monkeypatch):
    text = "EDI source text\r\n"
    sources = []

    def validate(**kwargs):
        sources.append(kwargs["src_file"].read())
        return True

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    assert edi_parser.validate_x12(text) == (True, None)
    assert sources == [text]


def test_validate_x12_returns_all_reported_reasons(monkeypatch):
    reasons = ["Control number mismatch", "Invalid maintenance code"]

    def validate(**kwargs):
        json.dump(
            {"errors": [{"err_str": reason} for reason in reasons]},
            kwargs["fd_json"],
        )
        return False

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    assert edi_parser.validate_x12("EDI source text") == (False, reasons)


def test_validate_x12_propagates_engine_errors(monkeypatch):
    error = RuntimeError("validation engine unavailable")

    def validate(**kwargs):
        raise error

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    with pytest.raises(RuntimeError) as captured:
        edi_parser.validate_x12("EDI source text")

    assert captured.value is error


@pytest.mark.parametrize(
    "report, reason",
    [
        (" \n", "EDI validation failed; no report was produced."),
        ('{"errors": []}', "Pyx12 validation failed without diagnostic details."),
    ],
)
def test_validate_x12_returns_fallback_when_report_has_no_reasons(
    report, reason, monkeypatch
):
    def validate(**kwargs):
        kwargs["fd_json"].write(report)
        return False

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    assert edi_parser.validate_x12("EDI source text") == (False, [reason])


def test_valid_file_uses_supplied_validator_then_parses(monkeypatch):
    calls = []
    parsed = {"source_file": "source.edi", "data": {}}

    def validator(path):
        calls.append(("validate", path))
        return True, None

    def parse(path):
        calls.append(("parse", path))
        return parsed

    monkeypatch.setattr(edi_parser, "parse_edi", parse)
    monkeypatch.setattr(
        edi_parser, "quarantine", lambda *args: pytest.fail("Valid file quarantined")
    )

    assert edi_parser.ingest_edi_files("source.edi", validator) == (
        "source.edi",
        parsed,
    )
    assert calls == [("validate", "source.edi"), ("parse", "source.edi")]


def test_invalid_file_is_quarantined_without_parsing(monkeypatch):
    reasons = ["Invalid date", "Invalid maintenance code"]
    quarantined = []
    monkeypatch.setattr(
        edi_parser, "parse_edi", lambda path: pytest.fail("Invalid file was parsed")
    )
    monkeypatch.setattr(
        edi_parser,
        "quarantine",
        lambda path, errors: quarantined.append((path, errors)),
    )

    assert edi_parser.ingest_edi_files("source.edi", lambda path: (False, reasons)) == (
        None,
        None,
    )
    assert quarantined == [("source.edi", reasons)]


@pytest.mark.parametrize("failing_stage", ["validator", "parse_edi", "quarantine"])
def test_ingestion_propagates_stage_errors(monkeypatch, failing_stage):
    error = RuntimeError(f"{failing_stage} unavailable")

    def validator(path):
        return (
            (False, ["Invalid date"]) if failing_stage == "quarantine" else (True, None)
        )

    def fail(*args):
        raise error

    monkeypatch.setattr(edi_parser, "parse_edi", lambda path: {"data": {}})
    monkeypatch.setattr(edi_parser, "quarantine", lambda *args: None)
    if failing_stage == "validator":
        validator = fail
    else:
        monkeypatch.setattr(edi_parser, failing_stage, fail)

    with pytest.raises(RuntimeError) as captured:
        edi_parser.ingest_edi_files("source.edi", validator)

    assert captured.value is error
