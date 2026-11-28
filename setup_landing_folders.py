from pathlib import Path


def main():
    incoming = Path("local_data_lake") / "incoming"
    for folder in ("edi_834", "edi_837"):
        (incoming / folder).mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    main()
