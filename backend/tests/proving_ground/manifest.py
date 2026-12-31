import tomllib
from pathlib import Path
from tempfile import mkdtemp
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveFloat,
    model_validator,
)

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
    vessel: Text | None = None
    columns: list[Text] = []
    faults: set[Fault] = set()
    style: Text | None = None
    report_mg_l: set[Text] = set()

    @property
    def reported(self) -> list[str]:
        return [c.replace("(g/L)", "(mg/L)") if c in self.report_mg_l else c for c in self.columns]

    @model_validator(mode="after")
    def check_format(self) -> Self:
        if any(c not in self.columns or not c.endswith(" (g/L)") for c in self.report_mg_l):
            raise ValueError("report_mg_l requires a listed g/L column")
        if self.kind in {"notes", "cedex"}:
            if self.columns or self.faults or self.style:
                raise ValueError("Notes and Cedex have fixed formats")
            return self
        if not self.columns or len(set(self.columns)) != len(self.columns):
            raise ValueError("Supply distinct simulator columns")
        if self.style and self.faults - {"several_vessels"}:
            raise ValueError("Site exports define their own faults")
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


class Operand(Model):
    vessel: Text
    metric: Text
    time: float | None = None


class Target(Model):
    metric: Text
    code: Text | None = None
    label: Text | None = None
    time: float | None = None
    calculation: Text | None = None
    inputs: list[Text | Operand] = Field(default_factory=list)
    unit: Text
    tolerance: Annotated[float, Field(ge=0)]

    @property
    def column(self) -> str:
        return f"{self.metric} ({self.unit})"


class Omission(Model, frozen=True):
    file: Text
    at: Text
    reason: Text


class Metric(Model):
    code: Text | None
    label: Text
    unit: Text | None


class Instrument(BaseModel):
    """Read just the shared fields of a validated instrument-specific recipe."""

    kind: Text
    columns: list[Text] = []
    report_mg_l: set[Text] = set()
    vessel: Text | None = None


class Job(BaseModel):
    job: Text


class Recipe[File: (Source, Instrument)](Model):
    story: Text
    job: Text
    duration_h: PositiveFloat
    start: AwareDatetime | None = None
    vessels: Annotated[int, Field(ge=1)] = 1
    vessel_labels: list[Text] = Field(default_factory=list)
    files: dict[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")], File]
    answers: list[Target] = Field(default_factory=list)
    metrics: dict[Text, Text] = Field(default_factory=dict)

    @property
    def names(self) -> list[str]:
        return self.vessel_labels or [f"V{i + 1:02}" for i in range(self.vessels)]

    def catalog(self, truth=None) -> dict[str, Metric]:
        """Include fixed-format instruments and derived outputs with no input column."""
        from app.db.seeds.metrics import get_metrics

        seeds = {m["code"]: m for m in get_metrics()}
        aliases = {}
        for code, metric in seeds.items():
            for alias in [metric["name"], code, *metric["alternative_names"]]:
                aliases.setdefault(alias.casefold(), set()).add(code)
        columns = {}
        for file in self.files.values():
            for col in file.columns:
                label, unit = split_unit(col)
                columns[label] = unit or label
            if file.kind == "cedex":
                columns.update(dict.fromkeys(CEDEX.values(), "g/L"))
        overrides = dict(self.metrics)
        display = {}
        if truth:
            for points in truth.readings.values():
                for p in points:
                    columns.setdefault(p.metric, p.unit)
                    if p.code:
                        overrides[p.metric] = p.code
        for target in [*self.answers, *(truth.answers if truth else [])]:
            columns[target.metric] = target.unit
            if target.code:
                overrides[target.metric] = target.code
            if target.label:
                display[target.metric] = target.label
        catalog = {}
        for label, unit in columns.items():
            code = overrides.get(label)
            if not code:
                options = aliases.get(f"{label} ({unit})".casefold()) or aliases.get(
                    label.casefold(), set()
                )
                if len(options) > 1:
                    raise ValueError(f"Specify the catalog code for {label!r} in [metrics]")
                code = next(iter(options), None)
            name = seeds[code]["name"] if code in seeds else label
            catalog[label] = Metric(code=code, label=display.get(label, name), unit=unit)
        return catalog


class SampleJob(Model):
    metric: Text
    unit: Text
    tolerance: Annotated[float, Field(ge=0)]
    method: Literal["log_slope", "yield", "productivity", "peak", "mean"]
    inputs: list[Text]
    window_h: tuple[float, float]


class Package(Recipe[Instrument]):
    model_config = ConfigDict(extra="ignore")
    steps: list[Job] = Field(default_factory=list)
    sample_jobs: list[SampleJob] = Field(default_factory=list)


class Lab(Recipe[Source]):
    sample_jobs: list[SampleJob] = Field(default_factory=list)
    seed: NonNegativeInt
    model: Literal[
        "ecoli_recombinant",
        "yeast_ethanol",
        "cho_fed_batch",
        "ecoli_glucose",
        "pichia_methanol",
        "bacillus_secreted",
        "corynebacterium",
        "streptomyces",
        "chemostat",
    ]
    scale_l: PositiveFloat | dict[Text, PositiveFloat]
    feed_start_h: PositiveFloat | None = None
    left_out: list[Omission]

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        extensions = dict(
            controller=".csv", offline=".xlsx", hplc=".csv", cedex=".txt", notes=".txt"
        )
        if isinstance(self.scale_l, dict) and len(self.scale_l) != self.vessels:
            raise ValueError("Supply one scale per vessel")
        if (
            not (self.answers or self.sample_jobs)
            or len(set(self.names)) != self.vessels
            or len(self.names) != self.vessels
        ):
            raise ValueError("Supply answers and a distinct name for each vessel")
        available = set()
        if self.feed_start_h is not None and self.feed_start_h >= self.duration_h:
            raise ValueError("Feeding must begin before harvest")
        for name, source in self.files.items():
            if not source.style and not name.endswith(extensions[source.kind]):
                raise ValueError(f"{name} needs {extensions[source.kind]}")
            if source.kind == "notes":
                continue
            if source.vessel and source.vessel not in self.names:
                raise ValueError(f"Unknown vessel for {name}")
            if (self.vessels > 1 and not source.vessel) != ("several_vessels" in source.faults):
                raise ValueError(f"Check vessel count for {name}")
            available.update(source.columns)
            if source.kind == "cedex":
                available.update([f"{label} (g/L)" for label in CEDEX.values()])
        if len({(a.metric, a.time) for a in self.answers}) != len(self.answers):
            raise ValueError("Use distinct answer metrics")
        for target in self.answers:
            if target.calculation:
                raise ValueError("A calculation requires an independently supplied answer key")
            if target.column not in available:
                raise ValueError(f"No source for {target.column}")
        for job in self.sample_jobs:
            if not 0 <= job.window_h[0] < job.window_h[1] <= self.duration_h:
                raise ValueError("Choose an interval within the run")
            if (
                len(job.inputs) != (2 if job.method == "yield" else 1)
                or not set(job.inputs) <= available
            ):
                raise ValueError("Supply observed inputs for the calculation")
        if any(item.file not in self.files for item in self.left_out):
            raise ValueError("Unknown source in left_out")
        return self


def load(path: Path) -> Lab:
    return Lab.model_validate(tomllib.loads((path / "lab.toml").read_text()))
