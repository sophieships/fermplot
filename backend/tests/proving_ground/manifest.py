import tomllib
from pathlib import Path
from tempfile import mkdtemp
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveFloat, model_validator

from scripts.synth_data.run_table import split_unit

LABS = Path(__file__).with_name("labs")
OUTPUT = LABS.parents[2] / "generated-data" / "proving-ground"
CEDEX = {"GLC3B": "Glucose", "LAC2B": "Lactate"}
Text = Annotated[str, Field(min_length=1)]
Fault = Literal[
    "decimal_comma",
    "day_first",
    "elapsed_hours",
    "missing_time",
    "repeated_header",
    "transposed",
    "several_vessels",
    "merged_header",
    "units_row",
    "comment",
    "percent_cells",
    "duplicate_sample",
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


def trial_folder() -> Path:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    return Path(mkdtemp(prefix="trial-", dir=OUTPUT))


class Source(Model):
    kind: Literal["controller", "offline", "hplc", "cedex", "notes"]
    columns: list[Text] = []
    faults: set[Fault] = set()
    report_mg_l: set[Text] = set()

    @property
    def reported(self) -> list[str]:
        return [c.replace("(g/L)", "(mg/L)") if c in self.report_mg_l else c for c in self.columns]

    @model_validator(mode="after")
    def check_format(self) -> Self:
        if any(c not in self.columns or not c.endswith(" (g/L)") for c in self.report_mg_l):
            raise ValueError("report_mg_l requires a listed g/L column")
        if self.kind in {"notes", "cedex"}:
            if self.columns or self.faults:
                raise ValueError("Notes and Cedex have fixed formats")
            return self
        if not self.columns or len(set(self.columns)) != len(self.columns):
            raise ValueError("Supply distinct simulator columns")
        faults = self.faults
        if self.kind != "offline" and faults & {"merged_header", "transposed", "percent_cells"}:
            raise ValueError("This format needs an offline workbook")
        if {"decimal_comma", "percent_cells"} <= faults:
            raise ValueError("Text decimals cannot carry a numeric percent format")
        if "percent_cells" in faults and not any(c.endswith(" (%)") for c in self.columns):
            raise ValueError("Percent cells need a percentage column")
        if {"day_first", "elapsed_hours"} <= faults:
            raise ValueError("Choose one clock")
        if {"merged_header", "transposed"} <= faults:
            raise ValueError("A merged title requires an upright table")
        if "duplicate_sample" in faults and self.kind == "controller":
            raise ValueError("Duplicate samples need an assay table")
        return self


class Target(Model):
    metric: Text
    unit: Text
    tolerance: Annotated[float, Field(ge=0)]

    @property
    def column(self) -> str:
        return f"{self.metric} ({self.unit})"


class Omission(Model, frozen=True):
    file: Text
    at: Text
    reason: Literal["duplicate sample", "missing time", "comment", "repeated header"]


class Lab(Model):
    story: Text
    job: Text
    seed: NonNegativeInt
    model: Literal["ecoli_recombinant", "yeast_ethanol", "cho_fed_batch"]
    scale_l: PositiveFloat
    duration_h: PositiveFloat
    feed_start_h: PositiveFloat | None = None
    vessels: Annotated[int, Field(ge=1)] = 1
    files: dict[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")], Source]
    answers: list[Target] = Field(min_length=1)
    left_out: list[Omission]
    metrics: dict[Text, Text] = Field(default_factory=dict)

    def catalog(self) -> dict[str, "Metric"]:
        """Bind the recipe's source labels to catalog identities before any file is read."""
        from app.db.seeds.metrics import get_metrics

        seeds = {m["code"]: m for m in get_metrics()}
        aliases = {}
        for code, metric in seeds.items():
            for alias in [metric["name"], code, *metric["alternative_names"]]:
                aliases.setdefault(alias.casefold(), set()).add(code)
        catalog = {}
        for file in self.files.values():
            columns = (
                [f"{label} (g/L)" for label in CEDEX.values()]
                if file.kind == "cedex"
                else file.columns
            )
            for col in columns:
                label, unit = split_unit(col)
                code = self.metrics.get(label)
                if not code:
                    options = aliases.get(col.casefold()) or aliases.get(label.casefold(), set())
                    if len(options) > 1:
                        raise ValueError(f"Specify the catalog code for {label!r} in [metrics]")
                    if not options:
                        catalog[label] = Metric(code=None, label=label, unit=unit)
                        continue
                    code = next(iter(options))
                catalog[label] = Metric(code=code, label=seeds[code]["name"], unit=unit or label)
        if unknown := self.metrics.keys() - catalog.keys():
            raise ValueError(f"Unknown metric labels {sorted(unknown)}")
        return catalog

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        extensions = dict(
            controller=".csv", offline=".xlsx", hplc=".csv", cedex=".txt", notes=".txt"
        )
        available = set()
        if self.feed_start_h is not None and self.feed_start_h >= self.duration_h:
            raise ValueError("Feeding must begin before harvest")
        for name, source in self.files.items():
            if not name.endswith(extensions[source.kind]):
                raise ValueError(f"{name} needs {extensions[source.kind]}")
            if source.kind == "notes":
                continue
            if (self.vessels > 1) != ("several_vessels" in source.faults):
                raise ValueError(f"Check vessel count for {name}")
            available.update(source.columns)
            if source.kind == "cedex":
                available.update([f"{label} (g/L)" for label in CEDEX.values()])
        if len({a.metric for a in self.answers}) != len(self.answers):
            raise ValueError("Use distinct answer metrics")
        for target in self.answers:
            if target.column not in available:
                raise ValueError(f"No source for {target.column}")
        if any(item.file not in self.files for item in self.left_out):
            raise ValueError("Unknown source in left_out")
        return self


class Metric(Model):
    code: Text | None
    label: Text
    unit: Text | None


def load(path: Path) -> Lab:
    return Lab.model_validate(tomllib.loads((path / "lab.toml").read_text()))
