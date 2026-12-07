from pathlib import Path
from stat import S_ISREG
from time import time
from uuid import NAMESPACE_URL, UUID, uuid5

from umsi_x_imetris_corporation_capstone.common.database import (
    completed_deliveries,
    quarantine,
)
from umsi_x_imetris_corporation_capstone.common.edi_parser import ingest_edi_files
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.database_upload_834 import (
    EnrollmentMatchError,
    upload_edi834,
)
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.transformations_834 import (
    transform_edi834_files,
)
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)


def run_edi834_pipeline(
    filepath_834: str,
    *,
    delivery_id: UUID | None = None,
    source_path: Path | None = None,
) -> None:
    source = str(Path(source_path or filepath_834).resolve())

    def reject(_path, reasons):
        quarantine(source, reasons, delivery_id=delivery_id)

    returned_filepath, edi_834_dict = ingest_edi_files(
        filepath=filepath_834, validator=validate_edi834, reject=reject
    )

    if returned_filepath is None:
        return

    if delivery_id is None:
        edi_834_dict["source_file"] = source
    rows = transform_edi834_files(returned_filepath, edi_834_dict, reject=reject)
    if rows is None:
        return

    try:
        upload_edi834(*rows, delivery_id=delivery_id, source_file=source)
    except EnrollmentMatchError as exc:
        reject(returned_filepath, [str(exc)])


def process_next_edi834(lake: Path) -> None:
    incoming = (lake / "incoming" / "edi_834").resolve()

    candidates = [
        (float("-inf"), path, UUID(path.parent.name))
        for path in (lake / "processing" / "edi_834").glob("*/*.edi")
    ]
    cutoff = time() - 30
    for path in incoming.glob("*.edi"):
        try:
            info = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue
        if S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
            delivery_id = uuid5(
                NAMESPACE_URL, f"{path.as_uri()}:{info.st_mtime_ns}:{info.st_size}"
            )
            candidates.append((info.st_mtime_ns, path, delivery_id))

    if not candidates:
        return
    completed = completed_deliveries([delivery_id for _, _, delivery_id in candidates])
    next_delivery = min(
        (candidate for candidate in candidates if candidate[2] not in completed),
        default=None,
    )
    if next_delivery is not None:
        _, path, delivery_id = next_delivery
        run_edi834_pipeline(
            str(path), delivery_id=delivery_id, source_path=incoming / path.name
        )
