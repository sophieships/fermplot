"""Read the pilot's instrument files into exact values on their native clocks."""

import csv
from bisect import bisect_left
from datetime import datetime, timedelta
from fractions import Fraction
from functools import cache
from itertools import pairwise
from xml.etree import ElementTree


def elapsed(stamp, origin):
    micros = (datetime.fromisoformat(stamp) - origin) // timedelta(microseconds=1)
    return Fraction(micros, 3_600_000_000)


class Series:
    """A native clock with linear interpolation inside its measured interval."""

    def __init__(self, hours, values):
        self.hours = tuple(hours)
        self.values = tuple(values)
        if len(self.hours) != len(self.values) or any(b <= a for a, b in pairwise(self.hours)):
            raise ValueError("A series needs one value per strictly increasing timestamp")

    def __call__(self, hour):
        i = bisect_left(self.hours, hour)
        if i < len(self.hours) and self.hours[i] == hour:
            return self.values[i]
        if i == 0 or i == len(self.hours):
            raise ValueError(f"No bracket at {hour} h")
        a, b = self.hours[i - 1 : i + 1]
        left, right = self.values[i - 1 : i + 1]
        return left + (right - left) * (hour - a) / (b - a)


def sheet_rows(archive, sheet):
    # OOXML stores decimal text. openpyxl resolves shared strings but rounds numeric cells.
    xml = ElementTree.fromstring(archive.read(sheet._worksheet_path))
    decimals = {
        cell.attrib["r"]: Fraction(text)
        for cell in xml.iterfind(".//{*}c")
        if cell.get("t", "n") == "n" and (text := cell.findtext("{*}v")) is not None
    }
    rows = sheet.iter_rows()
    headers = [cell.value for cell in next(rows)]
    return [
        dict(zip(headers, (decimals.get(c.coordinate, c.value) for c in row), strict=True))
        for row in rows
    ]


def controller(path, origin):
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file, delimiter=";"))
    hours = [elapsed(row["Timestamp"], origin) for row in rows]

    @cache
    def signal(column):
        return Series(hours, (Fraction(row[column].replace(",", ".")) for row in rows))

    return signal


def cedex(path):
    assays = {}
    with path.open(newline="") as file:
        for row in csv.reader(file, delimiter="\t"):
            if row[0] == "40":
                key = (row[2], row[6], row[8])
                if key in assays:
                    raise ValueError(f"Repeated Cedex result {key}")
                assays[key] = row[10]
    return assays
