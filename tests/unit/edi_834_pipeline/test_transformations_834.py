from datetime import date

import polars as pl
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
        "REF": [{"REF01": "0F", "REF02": "000123"}],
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


def test_member_update_without_coverage_has_nullable_fields_and_typed_empty_plans(
    member_update,
):
    effective = transaction_data(member_update)["file_effective_date"]
    assert effective.dtype == pl.Date
    assert effective.to_list() == [None]
    assert member_data(member_update).select(
        "subscriber_id", "edi_member_id"
    ).rows() == [("000123", None)]
    plans = coverage_data(member_update)
    assert plans.is_empty()
    assert dict(plans.schema) == {
        "maintenance_type": pl.String,
        "coverage_type": pl.String,
        "plan_description": pl.String,
        "coverage_tier": pl.String,
        "coverage_start_date": pl.Date,
        "coverage_end_date": pl.Date,
    }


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
    for first_name in ("LEE", "SAM"):
        members.append(
            {
                **members[0],
                "2100A": [{"NM1": [{"NM103": "DOE", "NM104": first_name}]}],
                "2300": [plan],
            }
        )

    assert (
        coverage_data(member_update)
        .select(
            "maintenance_type",
            "plan_description",
            "coverage_tier",
            "coverage_start_date",
            "coverage_end_date",
        )
        .rows()
        == [("024", None, None, date(2026, 1, 1), date(2026, 6, 30))] * 2
    )


@pytest.mark.parametrize(
    ("failed_stage", "expected_stages"),
    [
        ("member", ["member"]),
        ("transaction", ["member", "transaction"]),
        ("coverage", ["member", "transaction", "coverage"]),
    ],
    ids=["member", "transaction", "coverage"],
)
def test_transform_quarantines_once_and_stops_at_failed_stage(
    monkeypatch, failed_stage, expected_stages
):
    filepath = "incoming/update.edi"
    document = {"source_file": "update.edi", "data": {}}
    called = []
    quarantined = []

    def transform(stage):
        def run(data):
            called.append((stage, data))
            if stage == failed_stage:
                raise ValueError("invalid enrollment value")
            return pl.DataFrame()

        return run

    for stage in ("member", "transaction", "coverage"):
        monkeypatch.setattr(transformations_834, f"{stage}_data", transform(stage))
    monkeypatch.setattr(
        transformations_834,
        "quarantine",
        lambda path, reasons: quarantined.append((path, reasons)),
    )

    assert transformations_834.transform_edi834_files(filepath, document) is None
    assert called == [(stage, document) for stage in expected_stages]
    assert quarantined == [
        (
            filepath,
            [f"834 {failed_stage} transformation failed: invalid enrollment value"],
        )
    ]
