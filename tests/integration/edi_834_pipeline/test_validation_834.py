import pytest

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.edi_834_pipeline import validation_834

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("scenario", ["qc_anomalies", "ml_logical_anomalies"])
def test_structurally_valid_qc_and_ml_inputs_pass_834_validation(scenario):
    path = scenario_file(scenario)

    assert validation_834.validate_edi834(str(path)) == (True, None)


def test_missing_file_remains_an_operational_failure(tmp_path):
    with pytest.raises(FileNotFoundError):
        validation_834.validate_edi834(str(tmp_path / "missing.edi"))


@pytest.mark.parametrize(
    "content, reason",
    [(b"not an EDI file", "complete ISA"), (b"ISA*\xff", "ASCII encoding")],
)
def test_unreadable_edi_has_a_quarantine_reason(content, reason, tmp_path):
    path = tmp_path / "invalid.edi"
    path.write_bytes(content)

    valid, reasons = validation_834.validate_edi834(str(path))

    assert valid is False
    assert any(reason in error for error in reasons)


@pytest.mark.parametrize(
    "old, new, expected_reason",
    [
        pytest.param(
            "*^*00501", "*:*00501", "distinct printable", id="delimiter-collision"
        ),
        pytest.param(
            "*^*00501",
            "*U*00501",
            "distinct printable",
            id="legacy-alphanumeric-delimiter",
        ),
        pytest.param("ISA*", "\nISA*", "complete ISA", id="leading-newline"),
        pytest.param("N1*P5*", "N1*\nP5*", "line break inside", id="embedded-newline"),
        pytest.param("~\nGS*", "~~\nGS*", "empty segment", id="empty-segment"),
        pytest.param(
            "IEA*1*000000101~",
            "IEA*1*000000101~TRAILING",
            "Unterminated",
            id="trailing-content",
        ),
        pytest.param(
            "ST*834*", "ST**", "ST01 must be 834", id="missing-transaction-type"
        ),
        pytest.param(
            "ST*834*", "ST*835*", "ST01 must be 834", id="wrong-transaction-type"
        ),
        pytest.param(
            "GS*BE*", "GS*HC*", "GS01 must be BE", id="wrong-functional-group"
        ),
        pytest.param(
            "*00501*", "*00401*", "ISA12 must be 00501", id="wrong-envelope-version"
        ),
        pytest.param(
            "005010X220A1",
            "005010X220A2",
            "GS08 must be 005010X220A1",
            id="wrong-group-guide",
        ),
        pytest.param(
            "ST*834*0001*005010X220A1",
            "ST*834*0001*005010X220A2",
            "ST03 must be 005010X220A1",
            id="wrong-transaction-guide",
        ),
        pytest.param(
            "DMG*D8*19880324*F~",
            "DMG*D8*19880324*F**:RET~",
            "components 02 and 03",
            id="missing-composite-code",
        ),
        pytest.param(
            "DMG*D8*19880324*F~",
            "DMG*D8*19880324*F**::2186-5~",
            "components 02 and 03",
            id="missing-composite-qualifier",
        ),
        pytest.param(
            "DMG*D8*19880324*F~",
            "DMG*D8*19880324*F**:RET:2186-5:EXTRA~",
            "more than 3 components",
            id="excess-composite-components",
        ),
        pytest.param("*SARAH*", "*SARAH^JOAN*", "repetitions", id="nonrepeating-name"),
        pytest.param(
            "QTY*TO*3~",
            "QTY*TO*99~",
            "QTY TO declares 99; counted 3",
            id="member-total",
        ),
        pytest.param(
            "DMG*D8*19880324*F~",
            "DMG*D8*19880324*F**:RET:2186-5^:RET:2131-1~",
            "DMG05: repetitions are unsupported",
            id="valid-repetition-unsupported",
        ),
        pytest.param("SE*35*0001", "SE*35*0002", "SE", id="transaction-control"),
        pytest.param("GE*1*101", "GE*1*102", "GE", id="group-control"),
        pytest.param(
            "IEA*1*000000101", "IEA*1*000000102", "IEA", id="interchange-control"
        ),
        pytest.param("GE*1*101", "GE*2*101", "GE", id="group-count"),
        pytest.param("IEA*1*", "IEA*2*", "IEA", id="interchange-count"),
        pytest.param("GE*1*101", "GE**101", "GE", id="empty-group-count"),
        pytest.param("GE*1*101", "GE", "GE", id="missing-group-count"),
        pytest.param("SE*35*", "SE*99*", "SE count", id="pyx12-se-count"),
        pytest.param(
            "*261015*",
            "*261332*",
            ("ISA", "date", "without diagnostic details"),
            id="invalid-interchange-date",
        ),
    ],
)
def test_invalid_or_unsupported_834_returns_reasons(
    old, new, expected_reason, edi834_text, tmp_path
):
    assert old in edi834_text
    path = tmp_path / "invalid.edi"
    path.write_text(edi834_text.replace(old, new, 1), encoding="ascii")

    valid, reasons = validation_834.validate_edi834(str(path))

    assert valid is False
    fragments = (
        (expected_reason,) if isinstance(expected_reason, str) else expected_reason
    )
    assert any(fragment in reason for reason in reasons for fragment in fragments), (
        reasons
    )
