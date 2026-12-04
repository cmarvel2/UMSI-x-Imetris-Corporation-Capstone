import pytest

from tests.scenarios import scenario_file
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("scenario", ["qc_anomalies", "ml_logical_anomalies"])
def test_structurally_valid_qc_and_ml_inputs_pass_834_validation(scenario):
    path = scenario_file(scenario)

    data, reasons = validate_edi834(path.read_text(encoding="ascii", newline=""))
    assert data["ISA_LOOP"][0]["GS_LOOP"][0]["ST_LOOP"][0]["ST"][0]["ST01"] == "834"
    assert reasons is None


@pytest.mark.parametrize(
    "content, reason",
    [("not an EDI file", "complete ISA"), ("ISA*é", "ASCII encoding")],
)
def test_invalid_edi_text_has_a_quarantine_reason(content, reason):
    data, reasons = validate_edi834(content)

    assert data is None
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
    old, new, expected_reason, edi834_text
):
    assert old in edi834_text

    data, reasons = validate_edi834(edi834_text.replace(old, new, 1))

    assert data is None
    fragments = (
        (expected_reason,) if isinstance(expected_reason, str) else expected_reason
    )
    assert any(fragment in reason for reason in reasons for fragment in fragments), (
        reasons
    )
