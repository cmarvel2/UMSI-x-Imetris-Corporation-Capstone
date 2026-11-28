"""834 examples use fixed ISA11, SE counts and dependent NM101 corrections to the source documents."""

import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "edi834"
SCENARIOS = {
    item["id"]: item
    for item in json.loads((FIXTURES / "scenarios.json").read_text(encoding="utf-8"))
}
BUSINESS_VALID = [name for name, case in SCENARIOS.items() if case["business_valid"]]


def scenario_file(name):
    return FIXTURES / f"{name}.edi"


def walk_segments(node):
    for key, entries in node.items():
        for entry in entries:
            if f"{key}01" in entry:
                yield key, entry
            else:
                yield from walk_segments(entry)


def members(document):
    return document["data"]["ISA_LOOP"][0]["GS_LOOP"][0]["ST_LOOP"][0]["DETAIL"][0][
        "2000"
    ]
