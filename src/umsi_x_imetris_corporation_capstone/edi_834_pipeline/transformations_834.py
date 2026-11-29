import polars as pl


def transaction_data(edi_dictionary: dict) -> pl.DataFrame:
    rows = []

    for interchange in edi_dictionary["data"]["ISA_LOOP"]:
        for group in interchange["GS_LOOP"]:
            for transaction in group["ST_LOOP"]:
                header = transaction["HEADER"][0]
                dates = {
                    date["DTP01"]: date["DTP03"]
                    for date in header.get("DTP", [])
                }
                rows.append({
                    "transaction_index": len(rows),
                    "source_file": edi_dictionary["source_file"],
                    "isa_control": interchange["ISA"][0]["ISA13"],
                    "gs_control": group["GS"][0]["GS06"],
                    "st_control": transaction["ST"][0]["ST02"],
                    "batch_reference": header["BGN"][0]["BGN02"],
                    "file_effective_date": dates.get("007"),
                })

    df = pl.from_dicts(rows, schema={
        "transaction_index": pl.Int64,
        "source_file": pl.String,
        "isa_control": pl.String,
        "gs_control": pl.String,
        "st_control": pl.String,
        "batch_reference": pl.String,
        "file_effective_date": pl.String,
    })

    return df.sql("""
    SELECT * REPLACE (
    DATE(file_effective_date, '%Y%m%d') AS file_effective_date
    )
    FROM self
    """)


def member_data(edi_dictionary: dict) -> pl.DataFrame:
    transactions = (
        transaction
        for interchange in edi_dictionary["data"]["ISA_LOOP"]
        for group in interchange["GS_LOOP"]
        for transaction in group["ST_LOOP"]
    )
    rows = []

    for transaction_index, transaction in enumerate(transactions):
        members = (
            member
            for detail in transaction.get("DETAIL", [])
            for member in detail.get("2000", [])
        )
        for member_index, member in enumerate(members):
            ins = member["INS"][0]
            name = member["2100A"][0]["NM1"][0]
            subscriber_id = next(
                (ref["REF02"] for ref in member.get("REF", []) if ref["REF01"] == "0F"),
                None,
            )
            rows.append({
                "transaction_index": transaction_index,
                "member_index": member_index,
                "subscriber_id": subscriber_id,
                "member_id": name.get("NM109"),
                "first_name": name.get("NM104"),
                "last_name": name.get("NM103"),
                "is_subscriber": ins["INS01"] == "Y",
                "relationship_code": ins["INS02"],
                "maintenance_type": ins["INS03"],
            })

    return pl.from_dicts(rows, schema={
        "transaction_index": pl.Int64,
        "member_index": pl.Int64,
        "subscriber_id": pl.String,
        "member_id": pl.String,
        "first_name": pl.String,
        "last_name": pl.String,
        "is_subscriber": pl.Boolean,
        "relationship_code": pl.String,
        "maintenance_type": pl.String,
    })


def coverage_data(edi_dictionary: dict) -> pl.DataFrame:
    transactions = (
        transaction
        for interchange in edi_dictionary["data"]["ISA_LOOP"]
        for group in interchange["GS_LOOP"]
        for transaction in group["ST_LOOP"]
    )
    rows = []

    for transaction_index, transaction in enumerate(transactions):
        members = (
            member
            for detail in transaction.get("DETAIL", [])
            for member in detail.get("2000", [])
        )
        for member_index, member in enumerate(members):
            for coverage in member.get("2300", []):
                hd = coverage["HD"][0]
                dates = {
                    date["DTP01"]: date["DTP03"]
                    for date in coverage.get("DTP", [])
                }
                rows.append({
                    "transaction_index": transaction_index,
                    "member_index": member_index,
                    "maintenance_type": hd["HD01"],
                    "coverage_type": hd["HD03"],
                    "plan_description": hd.get("HD04"),
                    "coverage_tier": hd.get("HD05"),
                    "coverage_start_date": dates.get("348"),
                    "coverage_end_date": dates.get("349"),
                })

    df = pl.from_dicts(rows, schema={
        "transaction_index": pl.Int64,
        "member_index": pl.Int64,
        "maintenance_type": pl.String,
        "coverage_type": pl.String,
        "plan_description": pl.String,
        "coverage_tier": pl.String,
        "coverage_start_date": pl.String,
        "coverage_end_date": pl.String,
    })

    return df.sql("""
        SELECT * REPLACE (
            DATE(coverage_start_date, '%Y%m%d') AS coverage_start_date,
            DATE(coverage_end_date, '%Y%m%d') AS coverage_end_date
        )
        FROM self
    """)