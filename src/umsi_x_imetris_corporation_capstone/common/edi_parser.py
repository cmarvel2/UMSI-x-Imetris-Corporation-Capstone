import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

from pyx12.error_handler import errh_null
from pyx12.params import params
from pyx12.x12context import X12ContextReader
from pyx12.x12n_document import x12n_document

from umsi_x_imetris_corporation_capstone.common.database import quarantine

ValidationResult = tuple[dict, None] | tuple[None, list[str]]


class _SegmentTree:
    def __init__(self):
        self.root = {}
        self.active = []
        self.callback_error: Exception | None = None

    def add(self, segment, path, starts):
        seg_id = segment.get_seg_id()
        if seg_id in {"ISA", "GS", "ST"}:
            starts = starts | {f"{seg_id}_LOOP"}

        active = self.active
        common = 0
        while (
            common < min(len(active), len(path))
            and active[common][0] == path[common]
            and path[common] not in starts
        ):
            common += 1

        del active[common:]
        parent = active[-1][1] if active else self.root

        for loop_id in path[common:]:
            instance = {}
            parent.setdefault(loop_id, []).append(instance)
            active.append((loop_id, instance))
            parent = instance

        parent.setdefault(seg_id, []).append(
            {
                f"{seg_id}{index:02d}": (
                    [part.get_value() for part in element.elements]
                    if element.is_composite()
                    else element.get_value()
                )
                for index, element in enumerate(segment.elements, 1)
            }
        )

    def add_validated(self, segment, _reader, map_node, valid):
        if not valid or self.callback_error is not None:
            return
        try:
            path = map_node.x12path.loop_list
            starts = {path[-1]} if path and map_node.is_first_seg_in_loop() else set()
            self.add(segment, path, starts)
        except Exception as exc:  # noqa
            self.callback_error = exc


def _document(path: Path, data: dict) -> dict:
    return {
        "source_file": path.name,
        "ingested_at": datetime.now(UTC).isoformat(),
        "data": data,
    }


def _error_messages(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        message = value.get("err_str")
        if isinstance(message, str) and message:
            yield message

        for child in value.values():
            yield from _error_messages(child)

    elif isinstance(value, list):
        for child in value:
            yield from _error_messages(child)


def validate_x12(text: str) -> ValidationResult:
    report = StringIO()
    tree = _SegmentTree()

    with StringIO(text) as source:
        valid = x12n_document(
            param=params(),
            src_file=source,
            fd_997=None,
            fd_html=None,
            fd_json=report,
            callback=tree.add_validated,
        )

    if valid:
        if tree.callback_error is not None:
            raise tree.callback_error
        return tree.root, None

    report_text = report.getvalue()
    if not report_text.strip():
        return None, ["EDI validation failed; no report was produced."]

    reasons = list(_error_messages(json.loads(report_text)))

    return None, reasons or ["Pyx12 validation failed without diagnostic details."]


def parse_edi(file_path: str) -> dict:
    path = Path(file_path)
    tree = _SegmentTree()
    with path.open(encoding="utf-8") as source:
        reader = X12ContextReader(params(), errh_null(), source)
        for node in reader.iter_segments():
            tree.add(
                node.seg_data,
                node.cur_path.strip("/").split("/")[:-1],
                {loop.id for loop in node.start_loops},
            )
    return _document(path, tree.root)


def ingest_edi_files(
    filepath: str, validator: Callable[[str], ValidationResult], *, reject=None
) -> tuple[str, dict] | tuple[None, None]:

    path = Path(filepath)
    reject = reject or quarantine
    try:
        text = path.read_text(encoding="utf-8", newline="")
    except UnicodeDecodeError:
        reject(filepath, ["EDI input must use valid UTF-8 encoding."])
        return None, None

    data, reasons = validator(text)
    if data is None:
        reject(filepath, reasons)
        return None, None

    return filepath, _document(path, data)
