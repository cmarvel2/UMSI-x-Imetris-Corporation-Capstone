import os
from pathlib import Path

import pytest

from umsi_x_imetris_corporation_capstone.edi_834_pipeline import run_pipeline_834

pytestmark = pytest.mark.unit


def test_poll_retries_in_place_then_skips_completed_files(tmp_path, monkeypatch):
    monkeypatch.setattr(run_pipeline_834, "time", lambda: 100)
    incoming = tmp_path / "incoming" / "edi_834"
    incoming.mkdir(parents=True)
    for name, modified in (("older.edi", 10), ("later.edi", 20), ("writing.edi", 90)):
        path = incoming / name
        path.write_bytes(name.encode())
        os.utime(path, (modified, modified))

    attempts = []
    completed = set()

    def process(path, *, delivery_id, source_path):
        assert source_path == incoming / Path(path).name
        attempts.append((Path(path), delivery_id))
        if len(attempts) == 1:
            raise OSError("database unavailable")
        completed.add(delivery_id)

    monkeypatch.setattr(
        run_pipeline_834, "completed_deliveries", completed.intersection
    )
    monkeypatch.setattr(run_pipeline_834, "run_edi834_pipeline", process)
    with pytest.raises(OSError, match="database unavailable"):
        run_pipeline_834.process_next_edi834(tmp_path)

    for _ in range(3):
        run_pipeline_834.process_next_edi834(tmp_path)

    assert [path.name for path, _ in attempts] == [
        "older.edi",
        "older.edi",
        "later.edi",
    ]
    assert attempts[0] == attempts[1]
    assert attempts[2][1] != attempts[0][1]
    replacement = incoming / "older.edi"
    replacement.write_bytes(b"replacement delivery")
    os.utime(replacement, (30, 30))
    run_pipeline_834.process_next_edi834(tmp_path)
    assert len(attempts) == 4
    assert attempts[3][0] == replacement
    assert attempts[3][1] not in {attempts[0][1], attempts[2][1]}
    assert {path.name: path.read_bytes() for path in incoming.iterdir()} == {
        "older.edi": b"replacement delivery",
        "later.edi": b"later.edi",
        "writing.edi": b"writing.edi",
    }
    assert list(tmp_path.iterdir()) == [tmp_path / "incoming"]
