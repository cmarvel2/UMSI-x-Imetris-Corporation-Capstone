from datetime import date

from umsi_x_imetris_corporation_capstone.common.database import quarantine


def transaction_data(edi_dictionary: dict) -> list[dict]:
    rows = []
    source_file = edi_dictionary["source_file"]

    for interchange in edi_dictionary["data"]["ISA_LOOP"]:
        for group in interchange["GS_LOOP"]:
            for transaction in group["ST_LOOP"]:
                header = transaction["HEADER"][0]
                dates = {dtp["DTP01"]: dtp["DTP03"] for dtp in header.get("DTP", [])}
                effective_date = dates.get("007")
                rows.append(
                    {
                        "source_file": source_file,
                        "isa_control": interchange["ISA"][0]["ISA13"],
                        "gs_control": group["GS"][0]["GS06"],
                        "st_control": transaction["ST"][0]["ST02"],
                        "batch_reference": header["BGN"][0]["BGN02"],
                        "file_effective_date": (
                            date.fromisoformat(effective_date)
                            if effective_date is not None
                            else None
                        ),
                    }
                )

    return rows


def member_data(edi_dictionary: dict) -> list[dict]:
    members = (
        member
        for interchange in edi_dictionary["data"]["ISA_LOOP"]
        for group in interchange["GS_LOOP"]
        for transaction in group["ST_LOOP"]
        for detail in transaction.get("DETAIL", [])
        for member in detail.get("2000", [])
    )
    rows = []

    for member in members:
        ins = member["INS"][0]
        name = member["2100A"][0]["NM1"][0]
        subscriber_id = next(
            (ref["REF02"] for ref in member.get("REF", []) if ref["REF01"] == "0F"),
            None,
        )
        rows.append(
            {
                "subscriber_id": subscriber_id,
                "edi_member_id": name.get("NM109"),
                "first_name": name.get("NM104"),
                "last_name": name.get("NM103"),
                "is_subscriber": ins["INS01"] == "Y",
                "relationship_code": ins["INS02"],
                "maintenance_type": ins["INS03"],
            }
        )

    return rows


def coverage_data(edi_dictionary: dict) -> list[dict]:
    coverages = (
        coverage
        for interchange in edi_dictionary["data"]["ISA_LOOP"]
        for group in interchange["GS_LOOP"]
        for transaction in group["ST_LOOP"]
        for detail in transaction.get("DETAIL", [])
        for member in detail.get("2000", [])
        for coverage in member.get("2300", [])
    )
    rows = []

    for coverage in coverages:
        hd = coverage["HD"][0]
        dates = {dtp["DTP01"]: dtp["DTP03"] for dtp in coverage.get("DTP", [])}
        start = dates.get("348")
        end = dates.get("349")

        rows.append(
            {
                "maintenance_type": hd["HD01"],
                "coverage_type": hd["HD03"],
                "plan_description": hd.get("HD04"),
                "coverage_tier": hd.get("HD05"),
                "coverage_start_date": date.fromisoformat(start)
                if start is not None
                else None,
                "coverage_end_date": date.fromisoformat(end)
                if end is not None
                else None,
            }
        )

    return rows


def transform_edi834_files(
    filepath: str, edi_dictionary: dict
) -> tuple[list[dict], list[dict], list[dict]] | None:
    stage = "member"
    try:
        df_mem = member_data(edi_dictionary)

        stage = "transaction"
        df_tran = transaction_data(edi_dictionary)

        stage = "coverage"
        df_cov = coverage_data(edi_dictionary)
    except Exception as exc:  # noqa
        quarantine(filepath, [f"834 {stage} transformation failed: {exc}"])
        return None

    return df_mem, df_tran, df_cov
