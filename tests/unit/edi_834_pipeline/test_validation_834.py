import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline import validation_834

pytestmark = pytest.mark.unit


def test_totals_count_member_records_even_when_identifiers_repeat():
    segments = [
        ["ST", "834", "0001"],
        ["QTY", "TO", "2"],
        ["QTY", "ET", "1"],
        ["QTY", "DT", "1"],
        ["INS", "Y"],
        ["REF", "0F", "SAME"],
        ["INS", "N"],
        ["REF", "0F", "SAME"],
        ["SE"],
    ]
    assert validation_834.edi834_totals(segments) == []


@pytest.mark.parametrize(
    "qualifier, declared, diagnostic",
    [
        ("TO", "99", "counted 3"),
        ("ET", "7", "counted 1"),
        ("DT", "9", "counted 2"),
        ("TO", "", "not numeric"),
        ("TO", "sNaN", "sNaN"),
        ("TO", "-3", "-3"),
        ("TO", "3.5", "3.5"),
    ],
)
def test_incorrect_member_totals_identify_transaction_and_quantity(
    qualifier, declared, diagnostic
):
    segments = [
        ["ST", "834", "0001"],
        ["QTY", qualifier, declared],
        ["INS", "Y"],
        ["INS", "N"],
        ["INS", "N"],
        ["SE"],
    ]
    (reason,) = validation_834.edi834_totals(segments)
    assert f"ST 0001: QTY {qualifier}" in reason
    assert diagnostic in reason


def test_header_totals_are_optional():
    assert (
        validation_834.edi834_totals([["ST", "834", "0001"], ["INS", "Y"], ["SE"]])
        == []
    )


def test_totals_reset_between_transactions_and_identify_the_failing_transaction():
    segments = [
        ["ST", "834", "0001"],
        ["QTY", "TO", "1"],
        ["QTY", "ET", "1"],
        ["QTY", "DT", "0"],
        ["INS", "Y"],
        ["SE"],
        ["ST", "834", "0002"],
        ["QTY", "TO", "3"],
        ["QTY", "ET", "1"],
        ["QTY", "DT", "1"],
        ["INS", "Y"],
        ["INS", "N"],
        ["SE"],
    ]

    assert validation_834.edi834_totals(segments) == [
        "ST 0002: QTY TO declares 3; counted 2 INS records."
    ]


@pytest.mark.parametrize(
    "missing_tag, reason",
    [
        ("GS", "unexpected ST"),
        ("ST", "outside a transaction"),
        ("SE", "unexpected GE"),
        ("GE", "unexpected IEA"),
        ("IEA", "Missing trailer for ISA"),
    ],
)
def test_envelope_boundaries_are_required(missing_tag, reason, edi834_text):
    text = "\n".join(
        line
        for line in edi834_text.splitlines()
        if not line.startswith(missing_tag + "*")
    )

    assert any(reason in error for error in validation_834.edi834_gap_errors(text))


@pytest.mark.parametrize(
    "tags, reason",
    [
        ({"ISA", "GS", "GE", "IEA"}, "functional group has no transactions"),
        ({"ISA", "IEA"}, "interchange has no functional groups"),
    ],
)
def test_empty_envelopes_are_rejected(tags, reason, edi834_text):
    text = "\n".join(
        line for line in edi834_text.splitlines() if line.split("*", 1)[0] in tags
    )

    assert any(reason in error for error in validation_834.edi834_gap_errors(text))


def test_gap_errors_collect_composite_and_balancing_reasons(edi834_text):
    text = edi834_text.replace("DMG*D8*19880324*F~", "DMG*D8*19880324*F**:RET~")
    text = text.replace("QTY*TO*3~", "QTY*TO*99~")

    errors = validation_834.edi834_gap_errors(text)

    assert len(errors) == 2
    assert any("components 02 and 03" in error for error in errors)
    assert any("QTY TO declares 99; counted 3" in error for error in errors)
