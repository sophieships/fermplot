"""Bundle only the offline reader dependencies when building from the repository."""

from collections.abc import Generator, Mapping
from contextlib import chdir, contextmanager
from importlib import import_module
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
from tempfile import TemporaryDirectory
from types import ModuleType

_CORE = (
    "assay_reader_options",
    "assay_rows",
    "cedex_bio_ht",
    "digests",
    "elapsed",
    "metric_filter",
    "nucleoview",
    "numeric_cells",
    "parse_refusal_codes",
    "record_producers",
    "report_lines",
    "source_interpretation",
    "strict_timestamp",
    "vi_cell_xr",
    "withdrawal_kinds",
)


def _uv_build() -> ModuleType:
    return import_module("uv_build")


@contextmanager
def _sources() -> Generator[None, None, None]:
    if Path("fermplot/_readers").is_dir():
        yield
        return
    root = Path.cwd()
    app = root.parent
    ignore = ignore_patterns("__pycache__", "*.pyc", "records.json")
    with TemporaryDirectory() as directory:
        stage = Path(directory)
        copy2(root / "pyproject.toml", stage)
        copytree(root / "fermplot", stage / "fermplot", ignore=ignore)
        readers = stage / "fermplot/_readers"
        for name in ("core/layout_profile", "profile_library"):
            copytree(app / name, readers / "app" / name, ignore=ignore)
        for name in (
            "__init__",
            *(f"core/{name}" for name in _CORE),
            "kernel/refusals",
            "kernel/wire",
            "schemas/choice_coverage",
            "schemas/sample_storage",
        ):
            target = readers / "app" / f"{name}.py"
            target.parent.mkdir(parents=True, exist_ok=True)
            copy2(app / f"{name}.py", target)
        copytree(
            app.parents[1] / "scripts/layout_skeleton", readers / "layout_skeleton", ignore=ignore
        )
        with chdir(stage):
            yield


def build_sdist(sdist_directory: str, config_settings: Mapping[str, object] | None = None) -> str:
    with _sources():
        return _uv_build().build_sdist(sdist_directory, config_settings)


def build_wheel(
    wheel_directory: str,
    config_settings: Mapping[str, object] | None = None,
    metadata_directory: str | None = None,
) -> str:
    with _sources():
        return _uv_build().build_wheel(wheel_directory, config_settings, metadata_directory)


def build_editable(
    wheel_directory: str,
    config_settings: Mapping[str, object] | None = None,
    metadata_directory: str | None = None,
) -> str:
    return _uv_build().build_editable(wheel_directory, config_settings, metadata_directory)
