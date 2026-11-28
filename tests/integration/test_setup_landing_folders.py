import pytest

from setup_landing_folders import main

pytestmark = pytest.mark.integration


def test_landing_folders_can_be_initialized_again_with_existing_files(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    incoming = tmp_path / "local_data_lake" / "incoming"

    main()
    assert (incoming / "edi_837").is_dir()
    existing = incoming / "edi_834" / "pending.edi"
    existing.write_bytes(b"pending enrollment")
    main()

    assert existing.read_bytes() == b"pending enrollment"
