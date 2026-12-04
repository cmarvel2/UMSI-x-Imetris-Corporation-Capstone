from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.scenarios import (
    BUSINESS_VALID,
    SCENARIOS,
    members,
    scenario_file,
    walk_segments,
)
from umsi_x_imetris_corporation_capstone.common import edi_parser
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("scenario", BUSINESS_VALID)
def test_business_scenarios_preserve_members_and_segments(scenario):
    path = scenario_file(scenario)
    source = path.read_text(encoding="ascii").splitlines()
    _, result = edi_parser.ingest_edi_files(str(path), validate_edi834)

    parsed_members = members(result)
    assert len(parsed_members) == SCENARIOS[scenario]["members"]
    assert [member["REF"][0]["REF02"] for member in parsed_members] == [
        line.removesuffix("~").split("*")[2]
        for line in source
        if line.startswith("REF*0F*")
    ]
    assert [member["INS"][0]["INS01"] for member in parsed_members] == [
        line.split("*")[1] for line in source if line.startswith("INS*")
    ]
    # The source is the independent oracle for every element, including blanks and ISA padding.
    actual = Counter(
        "*".join([tag, *(values[f"{tag}{i:02}"] for i in range(1, len(values) + 1))])
        + "~"
        for tag, values in walk_segments(result["data"])
    )
    assert actual == Counter(source)


def test_parsed_metadata_records_source_and_current_utc_time(monkeypatch):
    path = scenario_file("employee_termination")
    instant = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(edi_parser, "datetime", Clock)

    result = edi_parser.parse_edi(str(path))

    ingested_at = datetime.fromisoformat(result["ingested_at"])
    assert result["source_file"] == path.name
    assert ingested_at.utcoffset() == UTC.utcoffset(ingested_at)
    assert ingested_at == instant


def test_termination_keeps_maintenance_codes_and_coverage_end_date():
    result = edi_parser.parse_edi(str(scenario_file("employee_termination")))
    member = members(result)[0]

    assert member["INS"][0]["INS03"] == "024"
    coverage = member["2300"][0]
    assert coverage["HD"][0]["HD01"] == "024"
    assert coverage["DTP"][0] == {
        "DTP01": "349",
        "DTP02": "D8",
        "DTP03": "20261031",
    }


def test_address_change_keeps_updated_demographics():
    result = edi_parser.parse_edi(str(scenario_file("address_change")))
    member = members(result)[0]
    name = member["2100A"][0]

    assert member["INS"][0]["INS03"] == "001"
    assert name["N3"][0]["N301"] == "888 NEW HORIZON WAY"
    assert name["N4"][0]["N401"] == "DEARBORN"
    assert name["N4"][0]["N403"] == "48120"


def test_staggered_coverage_dates_stay_with_their_own_products():
    result = edi_parser.parse_edi(str(scenario_file("staggered_coverage")))
    coverages = members(result)[0]["2300"]

    assert [(loop["HD"][0]["HD03"], loop["DTP"][0]["DTP03"]) for loop in coverages] == [
        ("HLT", "20261101"),
        ("DEN", "20261201"),
    ]


def test_audit_batch_preserves_replacement_intent_without_applying_it():
    result = edi_parser.parse_edi(str(scenario_file("full_replacement")))
    header = result["data"]["ISA_LOOP"][0]["GS_LOOP"][0]["ST_LOOP"][0]["HEADER"][0]

    assert header["BGN"][0]["BGN01"] == "22"
    assert header["BGN"][0]["BGN08"] == "4"
    assert members(result)[0]["INS"][0]["INS03"] == "030"


def test_newborn_stays_separate_from_subscriber_with_own_birth_and_coverage_dates():
    result = edi_parser.parse_edi(str(scenario_file("newborn_addition")))
    subscriber, newborn = members(result)

    assert subscriber["INS"][0]["INS01"] == "Y"
    assert newborn["INS"][0]["INS01"] == "N"
    assert newborn["INS"][0]["INS02"] == "19"
    assert newborn["2100A"][0]["DMG"][0]["DMG02"] == "20261010"
    assert newborn["2300"][0]["DTP"][0]["DTP03"] == "20261010"


def test_family_preserves_all_three_people_and_two_coverages_each():
    result = edi_parser.parse_edi(str(scenario_file("clean_family")))
    family = members(result)

    assert [member["INS"][0]["INS02"] for member in family] == ["18", "01", "19"]
    assert [
        [coverage["HD"][0]["HD03"] for coverage in member["2300"]] for member in family
    ] == [["HLT", "DEN"], ["HLT", "DEN"], ["HLT", "DEN"]]


def test_open_enrollment_preserves_each_family_members_effective_date():
    result = edi_parser.parse_edi(str(scenario_file("open_enrollment_family")))
    family = members(result)

    assert [member["2300"][0]["DTP"][0]["DTP03"] for member in family] == [
        "20270101",
        "20270101",
        "20270101",
    ]


@pytest.mark.parametrize("last_segment, count", [("DMG", 23), ("N4", 20)])
def test_members_without_coverage_still_count_toward_totals(
    last_segment, count, edi834_text, tmp_path
):
    omitted = (
        ("HD*", "DTP*348*") if last_segment == "DMG" else ("HD*", "DTP*348*", "DMG*")
    )
    lines = [line for line in edi834_text.splitlines() if not line.startswith(omitted)]
    path = tmp_path / "no-coverage.edi"
    path.write_text(
        "\n".join(lines).replace("SE*35*", f"SE*{count}*"), encoding="ascii"
    )

    _, document = edi_parser.ingest_edi_files(str(path), validate_edi834)
    family = members(document)
    assert len(family) == 3
    assert all("2300" not in member for member in family)
    name = family[0]["2100A"][0]
    assert ("DMG" in name) == (last_segment == "DMG")
    assert name["N4"][0]["N403"] == "48104"


def test_premium_and_other_insurance_belong_to_the_correct_plan(edi834_text, tmp_path):
    text = edi834_text.replace(
        "DTP*348*D8*20261101~",
        "DTP*348*D8*20261101~\nAMT*P3*250~\nCOB*P*POLICY123*1~",
        1,
    )
    path = tmp_path / "plan-details.edi"
    path.write_text(text.replace("SE*35*", "SE*37*"), encoding="ascii")

    _, document = edi_parser.ingest_edi_files(str(path), validate_edi834)
    health, dental = members(document)[0]["2300"]
    assert health["AMT"][0]["AMT02"] == "250"
    assert health["2320"][0]["COB"][0]["COB02"] == "POLICY123"
    assert "AMT" not in dental and "2320" not in dental


def test_alternate_delimiters_preserve_empty_and_composite_elements(
    edi834_text, tmp_path
):
    text = edi834_text.replace("19880324*F~", "19880324*F**:RET:2186-5~")
    path = tmp_path / "alternate.edi"
    path.write_text(text.translate(str.maketrans("*^:~", "|!>;")), encoding="ascii")

    _, document = edi_parser.ingest_edi_files(str(path), validate_edi834)
    family = members(document)
    assert len(family) == 3
    dmg = family[0]["2100A"][0]["DMG"][0]
    assert dmg["DMG04"] == ""
    assert dmg["DMG05"] == ["", "RET", "2186-5"]


@pytest.fixture(params=["parse", "validated-ingest"])
def read_document(request, monkeypatch):
    if request.param == "parse":
        return lambda path, validator: edi_parser.parse_edi(str(path))

    def second_reader(*args, **kwargs):
        pytest.fail("Validated ingestion started a second Pyx12 reader")

    monkeypatch.setattr(edi_parser, "X12ContextReader", second_reader)

    def ingest(path, validator):
        filepath, document = edi_parser.ingest_edi_files(str(path), validator)
        assert filepath == str(path)
        return document

    return ingest


def test_each_envelope_owns_its_transactions_and_trailers(tmp_path, read_document):
    first = scenario_file("single_new_hire").read_text(encoding="ascii")
    second = scenario_file("employee_termination").read_text(encoding="ascii")
    group = second[second.index("GS*") : second.index("IEA*")]
    transaction = group[group.index("ST*") : group.index("GE*")]
    path = tmp_path / "batch.edi"
    path.write_text(
        first.replace("GE*1*1~", transaction + "GE*2*1~").replace(
            "IEA*1*", group + "IEA*2*"
        )
        + second,
        encoding="ascii",
    )

    document = read_document(path, validate_edi834)
    interchanges = document["data"]["ISA_LOOP"]
    assert [(i["ISA"][0]["ISA13"], i["IEA"][0]["IEA02"]) for i in interchanges] == [
        ("000000001", "000000001"),
        ("000000003", "000000003"),
    ]
    first, second = interchanges
    a, b = first["GS_LOOP"]
    (c,) = second["GS_LOOP"]
    for group, control, transactions in [
        (a, "1", ["0001", "0003"]),
        (b, "3", ["0003"]),
        (c, "3", ["0003"]),
    ]:
        assert group["GS"][0]["GS06"] == group["GE"][0]["GE02"] == control
        assert [t["ST"][0]["ST02"] for t in group["ST_LOOP"]] == transactions
        assert [t["SE"][0]["SE02"] for t in group["ST_LOOP"]] == transactions


def test_professional_claim_keeps_each_service_with_its_charge_and_date(read_document):
    path = Path(__file__).resolve().parents[2] / "fixtures/edi837/two_service_lines.edi"

    document = read_document(path, edi_parser.validate_x12)
    transaction = document["data"]["ISA_LOOP"][0]["GS_LOOP"][0]["ST_LOOP"][0]
    subscriber = transaction["DETAIL"][0]["2000A"][0]["2000B"][0]
    (claim,) = subscriber["2300"]
    assert claim["CLM"][0]["CLM01"] == "CLAIM21"
    assert [
        (
            line["LX"][0]["LX01"],
            line["SV1"][0]["SV101"],
            line["SV1"][0]["SV102"],
            line["DTP"][0]["DTP03"],
        )
        for line in claim["2400"]
    ] == [
        ("1", ["HC", "99213"], "85", "20260120"),
        ("2", ["HC", "87880"], "40", "20260121"),
    ]


def test_validator_rejection_quarantines_even_after_successful_x12_validation(
    monkeypatch,
):
    path = str(scenario_file("single_new_hire"))
    reasons = ["Sender unavailable", "Batch on hold"]
    quarantined = []

    def reject(text):
        data, errors = validate_edi834(text)
        assert data is not None and errors is None
        return None, reasons

    monkeypatch.setattr(
        edi_parser, "quarantine", lambda p, errors: quarantined.append((p, errors))
    )
    assert edi_parser.ingest_edi_files(path, reject) == (None, None)
    assert quarantined == [(path, reasons)]


def test_ingestion_cannot_accept_an_invalid_replacement_after_validation(
    edi834_text, tmp_path, monkeypatch
):
    path = tmp_path / "enrollment.edi"
    path.write_text(edi834_text, encoding="ascii")
    quarantined = []
    monkeypatch.setattr(
        edi_parser,
        "quarantine",
        lambda filepath, reasons: quarantined.append((filepath, reasons)),
    )

    def validate_then_replace(text):
        result = validate_edi834(text)
        path.write_text(
            edi834_text.replace("QTY*TO*3~", "QTY*TO*99~"), encoding="ascii"
        )
        return result

    filepath, document = edi_parser.ingest_edi_files(str(path), validate_then_replace)
    assert filepath == str(path)
    transaction = document["data"]["ISA_LOOP"][0]["GS_LOOP"][0]["ST_LOOP"][0]
    assert transaction["HEADER"][0]["QTY"][0]["QTY02"] == "3"
    assert quarantined == []

    assert edi_parser.ingest_edi_files(str(path), validate_edi834) == (None, None)
    [(rejected_path, reasons)] = quarantined
    assert rejected_path == str(path)
    assert any("QTY TO declares 99; counted 3" in reason for reason in reasons)
