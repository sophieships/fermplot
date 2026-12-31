import tomllib
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveFloat, model_validator

LABS = Path(__file__).with_name("labs")
OUTPUT = LABS.parents[2] / "generated-data" / "proving-ground"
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


class Source(Model):
    kind: Literal["controller", "offline", "hplc", "cedex", "notes"]
    columns: list[Text] = []
    faults: set[Fault] = set()
    style: Text | None = None

    @model_validator(mode="after")
    def check_format(self) -> Self:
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


class Target(Model):
    metric: Text
    unit: Text
    tolerance: Annotated[float, Field(ge=0)]
    method: Literal["harvest", "log_slope", "yield", "productivity", "peak", "mean"] = "harvest"
    inputs: list[Text] = []
    window_h: tuple[float, float] | None = None

    @property
    def column(self) -> str:
        return f"{self.metric} ({self.unit})"


class Omission(Model, frozen=True):
    file: Text
    at: Text
    reason: Literal[
        "duplicate sample",
        "missing time",
        "comment",
        "repeated header",
        "failed sensor",
        "rejected injection",
        "dilution already applied",
    ]


class Lab(Model):
    story: Text
    job: Text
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
    duration_h: PositiveFloat
    feed_start_h: PositiveFloat | None = None
    vessels: Annotated[int, Field(ge=1)] = 1
    files: dict[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")], Source]
    answers: list[Target] = Field(min_length=1)
    left_out: list[Omission]

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        extensions = dict(
            controller=".csv", offline=".xlsx", hplc=".csv", cedex=".txt", notes=".txt"
        )
        if isinstance(self.scale_l, dict) and len(self.scale_l) != self.vessels:
            raise ValueError("Supply one scale per vessel")
        available = set()
        if self.feed_start_h is not None and self.feed_start_h >= self.duration_h:
            raise ValueError("Feeding must begin before harvest")
        for name, source in self.files.items():
            if not source.style and not name.endswith(extensions[source.kind]):
                raise ValueError(f"{name} needs {extensions[source.kind]}")
            if source.kind == "notes":
                continue
            if (self.vessels > 1) != ("several_vessels" in source.faults):
                raise ValueError(f"Check vessel count for {name}")
            available.update(source.columns)
            if source.kind == "cedex":
                available.update(["Glucose (g/L)", "Lactate (g/L)"])
        if len({a.metric for a in self.answers}) != len(self.answers):
            raise ValueError("Use distinct answer metrics")
        for target in self.answers:
            if target.method != "harvest":
                if (
                    not target.window_h
                    or not 0 <= target.window_h[0] < target.window_h[1] <= self.duration_h
                ):
                    raise ValueError("Choose an interval within the run")
                if (
                    len(target.inputs) != (2 if target.method == "yield" else 1)
                    or not set(target.inputs) <= available
                ):
                    raise ValueError("Supply observed inputs for the calculation")
            elif target.inputs or target.window_h or target.column not in available:
                raise ValueError(f"No source for {target.column}")
        if any(item.file not in self.files for item in self.left_out):
            raise ValueError("Unknown source in left_out")
        return self


def load(path: Path) -> Lab:
    return Lab.model_validate(tomllib.loads((path / "lab.toml").read_text()))
