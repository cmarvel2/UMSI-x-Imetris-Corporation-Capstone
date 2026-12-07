from datetime import date

import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline import transformations_834
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.transformations_834 import (
    coverage_data,
    member_data,
    transaction_data,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def member_update():
    member = {
        "INS": [{"INS01": "N", "INS02": "01", "INS03": "001"}],
        "REF": [
            {"REF01": "1L", "REF02": "GROUP1"},
            {"REF01": "0F", "REF02": "000123"},
        ],
        "2100A": [{"NM1": [{"NM103": "DOE", "NM104": "PAT"}]}],
    }
    transaction = {
        "ST": [{"ST02": "0001"}],
        "HEADER": [
            {"BGN": [{"BGN02": "B1"}], "DTP": [{"DTP01": "303", "DTP03": "20260501"}]}
        ],
        "DETAIL": [{"2000": [member]}],
    }
    group = {"GS": [{"GS06": "1"}], "ST_LOOP": [transaction]}
    return {
        "source_file": "update.edi",
        "data": {"ISA_LOOP": [{"ISA": [{"ISA13": "000000001"}], "GS_LOOP": [group]}]},
    }


def test_member_update_without_coverage_preserves_optional_fields(member_update):
    (transaction,) = transaction_data(member_update)
    (member,) = member_data(member_update)
    assert transaction["file_effective_date"] is None
    assert member["subscriber_id"] == "000123"
    assert member["edi_member_id"] is None
    assert coverage_data(member_update) == []


def test_later_groups_and_transactions_keep_their_rows(member_update):
    groups = member_update["data"]["ISA_LOOP"][0]["GS_LOOP"]
    (first,) = groups[0]["ST_LOOP"]
    groups[0]["ST_LOOP"].append({**first, "ST": [{"ST02": "0002"}]})
    groups.append(
        {"GS": [{"GS06": "2"}], "ST_LOOP": [{**first, "ST": [{"ST02": "0003"}]}]}
    )
    first["DETAIL"][0]["2000"][0]["2300"] = [
        {
            "HD": [{"HD01": "024", "HD03": "HLT"}],
            "DTP": [{"DTP01": "349", "DTP03": "20261031"}],
        }
    ]

    members, transactions, plans = transformations_834.transform_edi834_files(
        "update.edi", member_update
    )
    assert sorted((row["gs_control"], row["st_control"]) for row in transactions) == [
        ("1", "0001"),
        ("1", "0002"),
        ("2", "0003"),
    ]
    assert len(members) == 3
    assert [
        (row["coverage_start_date"], row["coverage_end_date"]) for row in plans
    ] == [(None, date(2026, 10, 31))] * 3


def test_coverage_dates_follow_qualifiers_and_identical_plan_rows_are_preserved(
    member_update,
):
    plan = {
        "HD": [{"HD01": "024", "HD03": "HLT"}],
        "DTP": [
            {"DTP01": "349", "DTP03": "20260630"},
            {"DTP01": "348", "DTP03": "20260101"},
        ],
    }
    group = member_update["data"]["ISA_LOOP"][0]["GS_LOOP"][0]
    members = group["ST_LOOP"][0]["DETAIL"][0]["2000"]
    for first_name, member_id in (("LEE", "000124"), ("SAM", "000125")):
        members.append(
            {
                **members[0],
                "2100A": [
                    {"NM1": [{"NM103": "DOE", "NM104": first_name, "NM109": member_id}]}
                ],
                "2300": [plan],
            }
        )

    expected = {
        "maintenance_type": "024",
        "coverage_type": "HLT",
        "plan_id": None,
        "policy_id": None,
        "plan_description": None,
        "coverage_tier": None,
        "coverage_start_date": date(2026, 1, 1),
        "coverage_end_date": date(2026, 6, 30),
    }
    assert coverage_data(member_update) == [
        {**expected, "transaction_index": 1, "edi_member_id": "000124"},
        {**expected, "transaction_index": 1, "edi_member_id": "000125"},
    ]


@pytest.mark.parametrize(
    ("failed_stage", "reason_detail"),
    [
        ("member", "INS"),
        ("transaction", "BGN"),
        ("coverage", "day"),
    ],
    ids=["member", "transaction", "coverage"],
)
def test_transform_quarantines_once_and_stops_at_failed_stage(
    monkeypatch, member_update, failed_stage, reason_detail
):
    filepath = "incoming/update.edi"
    quarantined = []
    transaction = member_update["data"]["ISA_LOOP"][0]["GS_LOOP"][0]["ST_LOOP"][0]
    member = transaction["DETAIL"][0]["2000"][0]

    def unexpected_stage(_):
        pytest.fail("Continued after transformation failure")

    if failed_stage == "member":
        del member["INS"]
        monkeypatch.setattr(transformations_834, "transaction_data", unexpected_stage)
    elif failed_stage == "transaction":
        del transaction["HEADER"][0]["BGN"]
    else:
        member["2300"] = [
            {
                "HD": [{"HD01": "024", "HD03": "HLT"}],
                "DTP": [{"DTP01": "349", "DTP03": "20260230"}],
            }
        ]
    if failed_stage != "coverage":
        monkeypatch.setattr(transformations_834, "coverage_data", unexpected_stage)
    monkeypatch.setattr(
        transformations_834,
        "quarantine",
        lambda path, reasons: quarantined.append((path, reasons)),
    )

    assert transformations_834.transform_edi834_files(filepath, member_update) is None
    [(source, [reason])] = quarantined
    assert source == filepath
    assert reason.startswith(f"834 {failed_stage} transformation failed:")
    assert reason_detail in reason
