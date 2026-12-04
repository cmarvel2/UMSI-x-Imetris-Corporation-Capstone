import json
from contextlib import suppress

import pytest

from umsi_x_imetris_corporation_capstone.common import edi_parser

pytestmark = pytest.mark.unit


def test_validate_x12_preserves_report_order_and_repeats_without_raw_values(
    monkeypatch,
):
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

    def validate(*, fd_json, **kwargs):
        json.dump(report, fd_json)
        return False

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    assert edi_parser.validate_x12("EDI source text") == (
        None,
        [
            "Envelope mismatch",
            "Invalid date",
            "Invalid date",
        ],
    )


def test_validate_x12_passes_text_to_pyx12(monkeypatch):
    text = "EDI source text\r\n"
    sources = []

    def validate(**kwargs):
        sources.append(kwargs["src_file"].read())
        return True

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    assert edi_parser.validate_x12(text) == ({}, None)
    assert sources == [text]


def test_validate_x12_propagates_engine_errors(monkeypatch):
    error = RuntimeError("validation engine unavailable")

    def validate(**kwargs):
        raise error

    monkeypatch.setattr(edi_parser, "x12n_document", validate)

    with pytest.raises(RuntimeError) as captured:
        edi_parser.validate_x12("EDI source text")

    assert captured.value is error


def test_validate_x12_propagates_tree_build_errors_even_when_pyx12_accepts(monkeypatch):
    error = ValueError("unreadable segment map")

    class BrokenMap:
        @property
        def x12path(self):
            raise error

    def validate(*, callback, **kwargs):
        # Pyx12 logs callback exceptions and continues validation.
        with suppress(ValueError):
            callback(None, None, BrokenMap(), True)
        return True

    monkeypatch.setattr(edi_parser, "x12n_document", validate)
    with pytest.raises(ValueError) as captured:
        edi_parser.validate_x12("ISA")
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

    assert edi_parser.validate_x12("EDI source text") == (None, [reason])


def test_ingestion_passes_exact_file_text_and_returns_validator_tree(tmp_path):
    path = tmp_path / "source.edi"
    path.write_bytes(b"ISA source\r\n")
    tree = {"ISA_LOOP": [{"ISA": [{"ISA13": "000000001"}]}]}

    def validator(text):
        assert text == "ISA source\r\n"
        return tree, None

    filepath, document = edi_parser.ingest_edi_files(str(path), validator)
    assert filepath == str(path)
    assert document["source_file"] == path.name
    assert document["data"] == tree


def test_ingestion_quarantines_invalid_utf8_before_validation(tmp_path, monkeypatch):
    path = tmp_path / "invalid.edi"
    path.write_bytes(b"ISA*\xff")
    quarantined = []
    monkeypatch.setattr(
        edi_parser,
        "quarantine",
        lambda filepath, reasons: quarantined.append((filepath, reasons)),
    )

    def validator(_):
        pytest.fail("Invalid UTF-8 reached the validator")

    assert edi_parser.ingest_edi_files(str(path), validator) == (None, None)
    assert quarantined == [(str(path), ["EDI input must use valid UTF-8 encoding."])]


def test_ingestion_propagates_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        edi_parser.ingest_edi_files(
            str(tmp_path / "missing.edi"), edi_parser.validate_x12
        )


@pytest.mark.parametrize("failing_stage", ["validator", "quarantine"])
def test_ingestion_propagates_stage_errors(tmp_path, monkeypatch, failing_stage):
    error = RuntimeError(f"{failing_stage} unavailable")
    path = tmp_path / "source.edi"
    path.write_text("EDI source text", encoding="ascii")

    def validator(_):
        return None, ["Invalid date"]

    def fail(*args):
        raise error

    if failing_stage == "validator":
        validator = fail
    else:
        monkeypatch.setattr(edi_parser, failing_stage, fail)

    with pytest.raises(RuntimeError) as captured:
        edi_parser.ingest_edi_files(str(path), validator)

    assert captured.value is error
