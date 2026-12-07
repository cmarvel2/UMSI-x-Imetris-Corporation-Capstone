from datetime import date

from umsi_x_imetris_corporation_capstone.common.database import quarantine


def transaction_data(edi_dictionary: dict) -> list[dict]:
    rows = []
    source_file = edi_dictionary["source_file"]

    for interchange in edi_dictionary["data"]["ISA_LOOP"]:
        isa_control = interchange["ISA"][0]["ISA13"]
        for group in interchange["GS_LOOP"]:
            for transaction in group["ST_LOOP"]:
                header = transaction["HEADER"][0]
                dates = {dtp["DTP01"]: dtp["DTP03"] for dtp in header.get("DTP", [])}
                effective_date = dates.get("007")
                rows.append(
                    {
                        "transaction_index": len(rows) + 1,
                        "source_file": source_file,
                        "isa_control": isa_control,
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


def _transaction_members(edi_dictionary: dict):
    transactions = (
        transaction
        for interchange in edi_dictionary["data"]["ISA_LOOP"]
        for group in interchange["GS_LOOP"]
        for transaction in group["ST_LOOP"]
    )
    for transaction_index, transaction in enumerate(transactions, 1):
        for detail in transaction.get("DETAIL", []):
            for member in detail.get("2000", []):
                yield transaction_index, member


def member_data(edi_dictionary: dict) -> list[dict]:
    rows = []

    for transaction_index, member in _transaction_members(edi_dictionary):
        ins = member["INS"][0]
        residence = member["2100A"][0]
        name = residence["NM1"][0]
        street = next(iter(residence.get("N3", [])), {})
        locality = next(iter(residence.get("N4", [])), {})
        subscriber_id = next(
            (ref["REF02"] for ref in member.get("REF", []) if ref["REF01"] == "0F"),
            None,
        )
        rows.append(
            {
                "transaction_index": transaction_index,
                "subscriber_id": subscriber_id,
                "edi_member_id": name.get("NM109"),
                "first_name": name.get("NM104"),
                "last_name": name.get("NM103"),
                "is_subscriber": ins["INS01"] == "Y",
                "relationship_code": ins["INS02"],
                "maintenance_type": ins["INS03"],
                "address_line_1": street.get("N301") or None,
                "address_line_2": street.get("N302") or None,
                "city": locality.get("N401") or None,
                "state_code": locality.get("N402") or None,
                "postal_code": locality.get("N403") or None,
                "country_code": locality.get("N404") or None,
            }
        )

    return rows


def coverage_data(edi_dictionary: dict) -> list[dict]:
    rows = []

    coverages = (
        (transaction_index, member, coverage)
        for transaction_index, member in _transaction_members(edi_dictionary)
        for coverage in member.get("2300", [])
    )
    for transaction_index, member, coverage in coverages:
        hd = coverage["HD"][0]
        references = {}
        for ref in coverage.get("REF", []):
            qualifier = ref["REF01"]
            value = ref.get("REF02")
            if (
                qualifier in {"CE", "1L"}
                and value
                and references.setdefault(qualifier, value) != value
            ):
                raise ValueError(f"Conflicting coverage references for REF*{qualifier}")
        dates = {dtp["DTP01"]: dtp["DTP03"] for dtp in coverage.get("DTP", [])}
        start = dates.get("348")
        end = dates.get("349")

        rows.append(
            {
                "transaction_index": transaction_index,
                "edi_member_id": member["2100A"][0]["NM1"][0].get("NM109"),
                "plan_id": references.get("CE"),
                "policy_id": references.get("1L"),
                "maintenance_type": hd["HD01"],
                "coverage_type": hd["HD03"],
                "plan_description": hd.get("HD04") or None,
                "coverage_tier": hd.get("HD05") or None,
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
