from datetime import date

from umsi_x_imetris_corporation_capstone.common.database import quarantine


class EnrollmentDataError(ValueError):
    """A source value cannot be mapped to a supported enrollment."""


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value is not None else None
    except ValueError as exc:
        raise EnrollmentDataError(str(exc)) from exc


def _transactions(edi_dictionary: dict):
    for interchange in edi_dictionary["data"]["ISA_LOOP"]:
        for group in interchange["GS_LOOP"]:
            for transaction in group["ST_LOOP"]:
                yield interchange, group, transaction


def transaction_data(edi_dictionary: dict) -> list[dict]:
    rows = []
    source_file = edi_dictionary["source_file"]
    for index, (interchange, group, transaction) in enumerate(
        _transactions(edi_dictionary), 1
    ):
        isa = interchange["ISA"][0]
        gs = group["GS"][0]
        header = transaction["HEADER"][0]
        beginning = header["BGN"][0]
        action = beginning.get("BGN08")
        if action != "2":
            raise EnrollmentDataError(f"Unsupported BGN08 action {action!r}.")
        sponsor = header.get("1000A", [{}])[0].get("N1", [{}])[0]
        payer = header.get("1000B", [{}])[0].get("N1", [{}])[0]
        dates = {dtp["DTP01"]: dtp["DTP03"] for dtp in header.get("DTP", [])}
        rows.append(
            {
                "transaction_index": index,
                "source_file": source_file,
                "isa_control": isa["ISA13"],
                "sender_id": isa["ISA06"].rstrip(" "),
                "receiver_id": isa["ISA08"].rstrip(" "),
                "gs_control": gs["GS06"],
                "group_sender_id": gs["GS02"],
                "group_receiver_id": gs["GS03"],
                "st_control": transaction["ST"][0]["ST02"],
                "batch_reference": beginning["BGN02"],
                "file_creation_date": _date(beginning.get("BGN03") or None),
                "file_creation_time": beginning.get("BGN04") or None,
                "file_effective_date": _date(dates.get("007")),
                "sponsor_name": sponsor.get("N102") or None,
                "sponsor_id_qualifier": sponsor.get("N103") or None,
                "sponsor_id": sponsor.get("N104") or None,
                "payer_name": payer.get("N102") or None,
                "payer_id_qualifier": payer.get("N103") or None,
                "payer_id": payer.get("N104") or None,
            }
        )
    return rows


def _transaction_members(edi_dictionary: dict):
    for index, (_, _, transaction) in enumerate(_transactions(edi_dictionary), 1):
        for detail in transaction.get("DETAIL", []):
            for member in detail.get("2000", []):
                yield index, member


def member_data(edi_dictionary: dict) -> list[dict]:
    rows = []

    for transaction_index, member in _transaction_members(edi_dictionary):
        ins = member["INS"][0]
        residence = member["2100A"][0]
        name = residence["NM1"][0]
        street = next(iter(residence.get("N3", [])), {})
        locality = next(iter(residence.get("N4", [])), {})
        demographics = next(iter(residence.get("DMG", [])), {})
        employment_start = next(
            (dtp["DTP03"] for dtp in member.get("DTP", []) if dtp["DTP01"] == "336"),
            None,
        )
        phone_number = next(
            (
                contact[number]
                for contact in residence.get("PER", [])
                for qualifier, number in (("PER03", "PER04"), ("PER05", "PER06"), ("PER07", "PER08"))
                if contact.get(qualifier) in {"TE", "HP", "WP", "CP", "AP"}
                and contact.get(number)
            ),
            None,
        )
        subscriber_id = next(
            (ref["REF02"] for ref in member.get("REF", []) if ref["REF01"] == "0F"),
            None,
        )
        rows.append(
            {
                "transaction_index": transaction_index,
                "subscriber_id": subscriber_id,
                "edi_member_id": name.get("NM109"),
                "id_qualifier": name.get("NM108"),
                "first_name": name.get("NM104"),
                "last_name": name.get("NM103"),
                "is_subscriber": ins["INS01"] == "Y",
                "relationship_code": ins["INS02"],
                "maintenance_type": ins["INS03"],
                "maintenance_reason_code": ins.get("INS04") or None,
                "benefit_status_code": ins.get("INS05") or None,
                "employment_status_code": ins.get("INS08") or None,
                "employment_start_date": _date(employment_start),
                "phone_number": phone_number,
                "birth_date": _date(demographics.get("DMG02") or None),
                "sex_code": demographics.get("DMG03") or None,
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
            if qualifier not in {"CE", "1L"} or not value:
                continue
            if references.setdefault(qualifier, value) != value:
                raise EnrollmentDataError(f"Conflicting coverage references for REF*{qualifier}")
        dates = {dtp["DTP01"]: dtp["DTP03"] for dtp in coverage.get("DTP", [])}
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
                "coverage_start_date": _date(dates.get("348")),
                "coverage_end_date": _date(dates.get("349")),
            }
        )

    return rows


def transform_edi834_files(
    filepath: str, edi_dictionary: dict, *, reject=None
) -> tuple[list[dict], list[dict], list[dict]] | None:
    stage = "transaction"
    try:
        transactions = transaction_data(edi_dictionary)
        stage = "member"
        members = member_data(edi_dictionary)
        stage = "coverage"
        coverages = coverage_data(edi_dictionary)
    except EnrollmentDataError as exc:
        (reject or quarantine)(filepath, [f"834 {stage} transformation failed: {exc}"])
        return None

    return members, transactions, coverages
