"""Read the numeric coordinates exported by one chart's Images and data command."""

import csv
import json
import sys
from io import TextIOWrapper
from math import isfinite
from zipfile import ZipFile


def readings(path):
    with ZipFile(path) as archive:
        (name,) = [name for name in archive.namelist() if name.endswith(".csv")]
        with archive.open(name) as file:
            for row in csv.DictReader(TextIOWrapper(file, encoding="utf-8-sig")):
                if row["Layer"] not in {"line", "scatter"} or not row["X"] or not row["Y"]:
                    continue
                x, y = float(row["X"]), float(row["Y"])
                if isfinite(x) and isfinite(y):
                    yield x, y


if __name__ == "__main__":
    print(json.dumps(list(readings(sys.argv[1]))))
