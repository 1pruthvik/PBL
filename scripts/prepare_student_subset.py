"""Reduce an official or archived UCI Student Performance CSV to safe model columns."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

KEEP = ("age", "studytime", "failures", "absences")
OUTPUT_FIELDS = (*KEEP, "passed")


def prepare(source: Path, destination: Path) -> int:
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";")
        if not set(KEEP + ("G3",)).issubset(reader.fieldnames or ()):
            raise ValueError("input must be UCI student-por.csv or student-mat.csv with the expected columns")
        destination.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with destination.open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
            writer.writeheader()
            for row in reader:
                values = {name: int(row[name]) for name in KEEP}
                grade = int(row["G3"])
                writer.writerow({**values, "passed": int(grade >= 10)})
                count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, nargs="?", default=Path("data/uci-student-performance-por-numeric.csv"))
    args = parser.parse_args()
    print(f"wrote {prepare(args.source, args.destination)} derived rows to {args.destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
