"""Synthetic site exports. Vendor references describe the instruments and export
options. Channel choices, templates, sample identifiers and faults are invented.
"""

import csv
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from openpyxl.utils import get_column_letter

from scripts.synth_data.run_table import split_unit
from tests.proving_ground.generate import START, Point, _workbook
from tests.proving_ground.manifest import Omission
from tests.proving_ground.microbial import TIME


class Table:
    def __init__(self, path, columns, omitted):
        self.path = path
        self.columns = columns
        self.omitted = omitted
        self.rows = []
        self.points = []

    def skip(self, at, reason):
        self.omitted.append(Omission(file=self.path.name, at=at, reason=reason))

    def add(
        self,
        data,
        prefix,
        *,
        sample=None,
        vessel="V01",
        suffix=(),
        columns=None,
        stamp=None,
        failed=None,
    ):
        cells = list(prefix)
        for key in columns or self.columns:
            row, col = len(self.rows) + 1, len(cells) + 1
            if key == failed:
                self.skip(f"{get_column_letter(col)}{row}", "failed sensor")
                cells.append(-9999)
                continue
            metric, unit = split_unit(key)
            value = round(data[key], 3)
            self.points.append(
                Point(
                    row=row,
                    column=col,
                    sample=sample,
                    vessel=vessel,
                    metric=metric,
                    unit=unit,
                    value=value,
                    time=stamp.isoformat() if stamp else data[TIME],
                )
            )
            cells.append(value)
        self.rows.append([*cells, *suffix])

    def save(self, sep=",", encoding="utf-8", comma=False, sheet=None, merge=False):
        if sheet:
            self.points = [p.model_copy(update={"sheet": sheet}) for p in self.points]
            _workbook(self.path, self.rows, [], merge, title=sheet)
            return
        with self.path.open("w", encoding=encoding, newline="") as handle:
            writer = csv.writer(handle, delimiter=sep)
            for row in self.rows:
                writer.writerow(
                    [str(v).replace(".", ",") if comma and isinstance(v, float) else v for v in row]
                )


def _dasware(table, run):
    # Eppendorf DASware control PF-133797, automatic Excel reports.
    table.rows = [
        ["DASware control | Fermentation EC-07 | Reaktor 3"],
        ["Prozesszeit", "R03", "R03", "R03", "R03", "Ereignis"],
        ["[h]", "Temperature [C]", "DO [%]", "pH", "Feed Delivered [kg]"],
    ]
    for row in run.trajectory:
        event = (
            "IPTG"
            if any(
                "induction" in name and row[TIME] - 0.25 < h <= row[TIME] for h, name in run.events
            )
            else ""
        )
        table.add(row, [row[TIME]], suffix=[event])
    table.save(sheet="R03 Online", merge=True)


def _od(table, run):
    # The bench reader's dilution-corrected result is copied into the last column.
    table.rows = [["Probe", "Laufzeit [h]", "Verdünnung (bereits verrechnet)", "OD 600"]]
    for i, row in enumerate(run.samples):
        code = f"EC07-{i:03}"
        row["OD 600 (AU)"] = row["OD 600"]
        dilution = next(n for n in (1, 2, 5, 10, 20, 50, 100) if row["OD 600"] / n < 0.9)
        table.add(row, [code, row[TIME], dilution], sample=code)
    table.skip(f"C2:C{len(table.rows)}", "dilution already applied")
    table.save(";", "cp1252", comma=True)


def _mfcs(table, run, restart):
    # BioPAT MFCS 4 operating instructions SBI6017-e, p.158, selected time frame.
    if restart:
        table.rows = [["Batch", "Zeit [min]", "Methanol Delivered [kg]", "DO [%]"]]
    else:
        table.rows = [
            ["BioPAT MFCS 4", "K11", "Prozessdaten"],
            ["Prozesszeit", "pH", "DO"],
            ["h", "", "%"],
        ]
    for row in run.trajectory:
        if (row[TIME] >= 24) == restart:
            table.add(row, ["K11", int(row[TIME] * 60)] if restart else [row[TIME]])
    table.save(";", "utf-8-sig", comma=True)


def _gas(table, run):
    # BlueSens BlueInOne Ferm simultaneous O2/CO2, logged across the autumn clock change.
    table.rows = [["BlueInOne FERM", "Abgas K11"], ["Ortszeit", "O2 (%)", "CO2 (%)"]]
    for row in run.trajectory:
        utc = datetime(2025, 10, 25, 6, tzinfo=UTC) + timedelta(hours=row[TIME])
        local = utc.astimezone(ZoneInfo("Europe/Berlin"))
        table.add(row, [local.isoformat(sep=" ")], stamp=utc)
    table.save("\t", "utf-16", comma=True)


def _methanol(table, run):
    table.rows = [
        ["GC-FID / K11", "Überstand 1:10"],
        [],
        ["Prozesszeit (h)", "Proben-ID", "Methanol (g/L)", "Status"],
    ]
    for i, row in enumerate(run.samples):
        if row[TIME] >= 12:
            code = f"K11/{i:02}"
            table.add(row, [row[TIME], code], sample=code, suffix=["freigegeben"])
    table.save(sheet="MeOH Überstand")


def _cbio(table, run):
    # GPC BIO, Pro-Lab, C-Bio 2 SQL batch CSV export.
    table.rows = [["Cuve", "Date", "Heure UTC", "pH", "Agitation (RPM)", "DO (%)"]]
    for row in run.trajectory:
        utc = START + timedelta(hours=row[TIME])
        table.add(row, ["F-2", utc.strftime("%d/%m/%Y"), utc.strftime("%H:%M:%S")], stamp=utc)
    table.save(";", "cp1252", comma=True)


def _hplc(table, run):
    # Agilent OpenLAB ChemStation 5991-2674EN, calibrated peak tables, local sequence report.
    table.rows = [
        ["Séquence", "Sucres et alcools", "RID1 A"],
        [],
        [
            "Échantillon",
            "Culture (h)",
            "Inj.",
            "TR (min)",
            "Composé",
            "Quantité",
            "Unité",
            "Validation",
        ],
    ]
    for i, row in enumerate(run.samples):
        code = f"F2-{i:02}"
        repeat = row[TIME] == 24
        if repeat:
            table.skip(str(len(table.rows) + 1), "rejected injection")
            table.rows.append(
                [
                    code,
                    row[TIME],
                    1,
                    21.32,
                    "Ethanol",
                    round(row["Ethanol (g/L)"] / 2, 3),
                    "g/L",
                    "Rejetée : dilution",
                ]
            )
        for rt, key in zip((9.2, 21.32), table.columns, strict=True):
            metric, unit = split_unit(key)
            table.add(
                row,
                [code, row[TIME], 2 if repeat and rt > 20 else 1, rt, metric],
                columns=[key],
                sample=code,
                suffix=[unit, "Validée"],
            )
    table.save(";", "utf-8-sig", comma=True)


def _eve(table, run):
    # INFORS HT eve bioprocess platform, batch reports with linked offline measurements.
    table.rows = [
        ["Forsøg", "LYS-5"],
        ["Enhed", "Minifors 2 / venstre"],
        [],
        ["Tid [h]", "DO [%]", "pH", "Fase"],
    ]
    for row in run.trajectory:
        table.add(row, [row[TIME]], suffix=["Batch"])
    table.save(sheet="Procesværdier")


def _lysine(table, run):
    table.rows = [
        ["Prøve nr.", "Tid efter podning (timer)", "L-lysine (g/L)", "Glucose (g/L)", "Bemærkning"]
    ]
    for i, row in enumerate(run.samples):
        code = f"L-{i + 1:02}"
        table.add(
            row,
            [code, row[TIME]],
            sample=code,
            suffix=["taget før høst" if i == len(run.samples) - 1 else ""],
        )
    table.save(";", "cp1252", comma=True)


def _labview(table, run):
    # NI, Specification for the LabVIEW Measurement File, one shared X column.
    count = len(run.trajectory)
    table.rows = [
        ["LabVIEW Measurement"],
        ["Writer_Version", 2],
        ["Reader_Version", 2],
        ["Separator", "Tab"],
        ["Decimal_Separator", "."],
        ["Multi_Headings", "No"],
        ["X_Columns", "One"],
        ["Time_Pref", "Relative"],
        ["Date", "2025/03/17"],
        ["Time", "08:00:00.000000"],
        ["***End_of_Header***"],
        [],
        ["Channels", 2],
        ["Samples", count, count],
        ["Date", "2025/03/17", "2025/03/17"],
        ["Time", "08:00:00.000000", "08:00:00.000000"],
        ["X_Dimension", "Time", "Time"],
        ["X0", 0, 0],
        ["Delta_X", 900, 900],
        ["***End_of_Header***"],
        ["X_Value", "Torque (N.m)", "DO (%)", "Comment"],
    ]
    for row in run.trajectory:
        fault = row[TIME] == 44
        if fault:
            table.skip(f"D{len(table.rows) + 1}", "instrument comment")
        table.add(
            row,
            [int(row[TIME] * 3600)],
            failed="DO (%)" if fault else None,
            suffix=["DO probe disconnected" if fault else ""],
        )
    table.save("\t")


def _rheology(table, run):
    table.rows = [
        ["RV / spindle 2 / 60 rpm / 28 °C"],
        ["Tube", "Age (h)", "Viscosity (mPa.s)", "Dry Cell Weight (g/L)"],
    ]
    for i, row in enumerate(run.samples):
        code = f"MYC.{i + 1}"
        table.add(row, [code, row[TIME]], sample=code)
    table.rows[0].extend(["", "", ""])
    table.rows = list(zip(*table.rows, strict=True))
    table.points = [p.model_copy(update={"column": p.row, "row": p.column}) for p in table.points]
    table.save(sheet="Broth @ 60 rpm")


def _biocommand(table, run):
    # Eppendorf BioCommand brochure 52574, loop PV/SP and process events.
    table.rows = [["Run ID", "Bac-14"], ["Date/Time (UTC)", "DO.PV (%)", "pH.PV", "pH.SP"]]
    for row in run.trajectory:
        utc = START + timedelta(hours=row[TIME])
        table.add(
            {**row, "DO.PV (%)": row["DO (%)"], "pH.PV": row["pH"]},
            [utc.strftime("%m/%d/%Y %I:%M:%S %p")],
            stamp=utc,
        )
    table.save()


def _enzyme(table, run):
    table.rows = [
        [
            "Plate ID",
            "Well",
            "Sample ID",
            "Time (h)",
            "Product Concentration (g/L)",
            "Protease Activity (AU/mL)",
        ]
    ]
    for i, row in enumerate(run.samples):
        if row[TIME] >= 12:
            code = f"B14-{i:02}"
            table.add(
                row, ["EL-09", f"{'ABCDEFGH'[i % 8]}{1 + i // 8:02}", code, row[TIME]], sample=code
            )
    table.save()


def _historian(table, run):
    # AVEVA Historian, Display Options (53105), narrow cyclic retrieval.
    table.rows = [["DateTime", "TagName", "Value", "EngineeringUnit", "Quality"]]
    for row in run.trajectory:
        utc = START + timedelta(hours=row[TIME])
        for key in table.columns:
            metric, unit = split_unit(key)
            tag = f"CSTR10.{metric}"
            table.add(
                {f"{tag} ({unit})": row[key]},
                [utc.isoformat(), tag],
                columns=[f"{tag} ({unit})"],
                stamp=utc,
                suffix=[unit, 0],
            )
    table.save()


def _effluent(table, run):
    table.rows = [
        ["CSTR10 / effluent every 4 h"],
        ["Hours", "Bottle", "Glucose (g/L)", "Dry Cell Weight (g/L)"],
    ]
    for i, row in enumerate(run.samples):
        code = f"E{i:03}"
        table.add(row, [row[TIME], code], sample=code)
    table.save("\t")


def _scale(table, runs, online):
    # Securecell Lucullus SCADA, cross-process data export for upscaling.
    if online:
        table.rows = [["Process", "Process time [h]", "Agitation [RPM]", "Airflow [vvm]", "DO [%]"]]
    else:
        table.rows = [
            ["Transfer lot 19", "SEC assay"],
            ["Sample", "Age [h]", "Unit", "Product Concentration (g/L)"],
        ]
    for vessel, run in runs.items():
        for i, row in enumerate(run.trajectory if online else run.samples):
            if online:
                table.add(row, [vessel, row[TIME]], vessel=vessel)
            elif row[TIME] >= 12:
                code = f"{vessel}/{i}"
                table.add(row, [code, row[TIME], vessel], sample=code, vessel=vessel)
    table.save(";", sheet=None if online else "SEC lots")


def write(path, source, runs, omitted):
    table = Table(path, source.columns, omitted)
    run = next(iter(runs.values()))
    if source.style in {"mfcs", "restart"}:
        _mfcs(table, run, source.style == "restart")
    elif source.style in {"lucullus", "sec"}:
        _scale(table, runs, source.style == "lucullus")
    else:
        writers = {
            "dasware": _dasware,
            "od": _od,
            "gas": _gas,
            "methanol": _methanol,
            "cbio": _cbio,
            "hplc": _hplc,
            "eve": _eve,
            "lysine": _lysine,
            "labview": _labview,
            "viscosity": _rheology,
            "biocommand": _biocommand,
            "enzyme": _enzyme,
            "historian": _historian,
            "effluent": _effluent,
        }
        writers[source.style](table, run)
    return table.points
