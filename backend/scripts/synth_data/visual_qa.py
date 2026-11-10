"""Visual and numeric QA for synthetic company-history corpora."""

from __future__ import annotations

import argparse
import csv
import html
import json
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from typing import Any

from scripts.synth_data.models import SyntheticRunManifest

Series = dict[str, list[tuple[float, float]]]

NON_NEGATIVE_TOKENS = [
    "od",
    "density",
    "weight",
    "delivered",
    "concentration",
    "product",
    "productivity",
    "yield",
    "glucose",
    "glycerol",
    "methanol",
    "ethanol",
    "acetate",
    "lactate",
    "ammonia",
    "glutamine",
    "glutamate",
    "osmolality",
    "ivcd",
    "diameter",
    "protease",
    "foam",
    "viscosity",
    "penicillin",
    "cer",
    "our",
    "agitation",
    "do ",
    "do (",
    "viability",
]

FAMILY_ORDER = [
    "ecoli_recombinant",
    "cho_fed_batch",
    "pichia_methanol",
    "yeast_ethanol",
    "bacillus_secreted",
    "penicillium_penicillin",
]

FAMILY_METRICS = {
    "ecoli_recombinant": [
        ("Product Concentration (g/L)", "#2563eb"),
        ("Dry Cell Weight (g/L)", "#059669"),
        ("Glucose (g/L)", "#d97706"),
        ("Acetate (g/L)", "#dc2626"),
    ],
    "cho_fed_batch": [
        ("Product Concentration (g/L)", "#2563eb"),
        ("Viable Cell Density (10^6 cells/mL)", "#059669"),
        ("Viability (%)", "#64748b"),
        ("Lactate (g/L)", "#dc2626"),
        ("Ammonia (mM)", "#7c3aed"),
    ],
    "pichia_methanol": [
        ("Product Concentration (g/L)", "#2563eb"),
        ("Dry Cell Weight (g/L)", "#059669"),
        ("Glycerol (g/L)", "#d97706"),
        ("Methanol (g/L)", "#dc2626"),
        ("DO (%)", "#7c3aed"),
    ],
    "yeast_ethanol": [
        ("Ethanol (g/L)", "#2563eb"),
        ("Dry Cell Weight (g/L)", "#059669"),
        ("Glucose (g/L)", "#d97706"),
        ("Glycerol (g/L)", "#dc2626"),
        ("Viability (%)", "#64748b"),
    ],
    "bacillus_secreted": [
        ("Product Concentration (g/L)", "#2563eb"),
        ("Dry Cell Weight (g/L)", "#059669"),
        ("Glucose (g/L)", "#d97706"),
        ("Acetate (g/L)", "#dc2626"),
        ("Protease Activity (AU/mL)", "#7c3aed"),
    ],
    "penicillium_penicillin": [
        ("Penicillin (g/L)", "#2563eb"),
        ("Dry Cell Weight (g/L)", "#059669"),
        ("Glucose (g/L)", "#d97706"),
        ("Lactose (g/L)", "#dc2626"),
        ("Broth Viscosity (cP)", "#7c3aed"),
    ],
}

SHORT_LABELS = {
    "Product Concentration (g/L)": "Product",
    "Dry Cell Weight (g/L)": "DCW",
    "Glucose (g/L)": "Glucose",
    "Acetate (g/L)": "Acetate",
    "Viable Cell Density (10^6 cells/mL)": "VCD",
    "Viability (%)": "Viability",
    "Lactate (g/L)": "Lactate",
    "Ammonia (mM)": "Ammonia",
    "Glycerol (g/L)": "Glycerol",
    "Methanol (g/L)": "Methanol",
    "DO (%)": "DO",
    "Ethanol (g/L)": "Ethanol",
    "Protease Activity (AU/mL)": "Protease",
    "Penicillin (g/L)": "Penicillin",
    "Lactose (g/L)": "Lactose",
    "Broth Viscosity (cP)": "Viscosity",
}


def main() -> None:
    """Run visual QA and write SVG plus JSON reports."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    entries = _read_manifest(args.manifest)
    base_dir = args.manifest.resolve().parent
    corpus = _load_corpus(base_dir, entries)
    report = _qa_report(entries, corpus)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "visual_qa_report.json").write_text(json.dumps(report, indent=2) + "\n")
    (args.out / "process_family_normalized.svg").write_text(_normalized_family_svg(entries, corpus))
    print(f"wrote {args.out / 'process_family_normalized.svg'}")
    print(f"wrote {args.out / 'visual_qa_report.json'}")
    if args.strict and report["failed_checks"]:
        raise SystemExit(f"Visual QA found {len(report['failed_checks'])} failed checks")


def _read_manifest(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        # Validated on read so corpus/QA drift fails here, not as a downstream KeyError.
        entries.append(SyntheticRunManifest.model_validate_json(line).model_dump())
    return entries


def _load_corpus(base_dir: Path, entries: list[dict[str, Any]]) -> dict[str, Series]:
    return {entry["run_name"]: _parse_csv(base_dir / entry["csv_path"]) for entry in entries}


def _parse_csv(path: Path) -> Series:
    rows = list(csv.reader(path.open()))
    header = rows[0]
    time_column_by_metric: dict[str, int] = {}
    current_time_idx: int | None = None
    for idx, column in enumerate(header):
        if column.startswith("Time (h)"):
            current_time_idx = idx
        elif current_time_idx is not None:
            time_column_by_metric[column] = current_time_idx

    series: Series = {metric: [] for metric in time_column_by_metric}
    for row in rows[1:]:
        for metric, time_idx in time_column_by_metric.items():
            value_idx = header.index(metric)
            if (
                time_idx >= len(row)
                or value_idx >= len(row)
                or not row[time_idx]
                or not row[value_idx]
            ):
                continue
            # Empty cells are filtered above, so a ValueError is a non-numeric cell: corpus
            # corruption a QA tool must surface, not drop.
            try:
                series[metric].append((float(row[time_idx]), float(row[value_idx])))
            except ValueError as exc:
                raise ValueError(
                    f"{path.name}: non-numeric value for metric {metric!r} "
                    f"(time={row[time_idx]!r}, value={row[value_idx]!r})"
                ) from exc
    return series


def _qa_report(entries: list[dict[str, Any]], corpus: dict[str, Series]) -> dict[str, Any]:
    failed: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for entry in entries:
        run_name = entry["run_name"]
        series = corpus[run_name]
        # A sensor-pathology run carries deliberate impossible values (its truth file lists
        # them as expected validation flags), so a negative reading there is a warning.
        pathology = entry.get("anomaly_profile") == "pathology"
        _check_non_negative(run_name, series, warnings if pathology else failed)
        _check_cumulative_feeds(run_name, series, failed)
        _check_family_signature(entry, series, failed, warnings)
    return {
        "run_count": len(entries),
        "families": sorted({entry["model_key"] for entry in entries}),
        "failed_checks": failed,
        "warnings": warnings,
    }


def _check_non_negative(run_name: str, series: Series, failed: list[dict[str, Any]]) -> None:
    for metric, points in series.items():
        if not _cannot_be_negative(metric):
            continue
        negatives = [(time_h, value) for time_h, value in points if value < -1e-9]
        if negatives:
            failed.append(
                {
                    "run_name": run_name,
                    "metric": metric,
                    "check": "non_negative",
                    "first_failure": negatives[0],
                }
            )


def _check_cumulative_feeds(run_name: str, series: Series, failed: list[dict[str, Any]]) -> None:
    for metric, points in series.items():
        if "Delivered" not in metric:
            continue
        values = [value for _, value in points]
        for previous, current in pairwise(values):
            if current + 0.05 < previous:
                failed.append(
                    {
                        "run_name": run_name,
                        "metric": metric,
                        "check": "monotonic_cumulative_feed",
                        "first_failure": [previous, current],
                    }
                )
                break


def _check_family_signature(
    entry: dict[str, Any],
    series: Series,
    failed: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    family = entry["model_key"]
    run_name = entry["run_name"]
    # Underperforming runs are defined as 50-75 % of a normal run's product and peaks, so
    # the family minimums are derated for them; pathology runs keep normal biology.
    derate = 0.5 if entry.get("anomaly_profile") == "underperforming" else 1.0
    if family == "ecoli_recombinant":
        _require_less_than(run_name, "Acetate (g/L)", _first(series, "Acetate (g/L)"), 1.0, failed)
        _require_increase(run_name, "Product Concentration (g/L)", series, failed)
    elif family == "cho_fed_batch":
        _require_increase(run_name, "Product Concentration (g/L)", series, failed)
        _require_peak(
            run_name,
            "Viable Cell Density (10^6 cells/mL)",
            series,
            minimum=8.0 * derate,
            failed=failed,
        )
        if _last(series, "Viability (%)") > _first(series, "Viability (%)"):
            warnings.append({"run_name": run_name, "check": "cho_viability_decline"})
    elif family == "pichia_methanol":
        _require_increase(run_name, "Product Concentration (g/L)", series, failed)
        _require_less_than(run_name, "final_glycerol", _last(series, "Glycerol (g/L)"), 2.0, failed)
        _require_peak(run_name, "Methanol (g/L)", series, minimum=0.3 * derate, failed=failed)
        _require_peak(
            run_name, "Dry Cell Weight (g/L)", series, minimum=35.0 * derate, failed=failed
        )
        _require_less_than(
            run_name, "first_product", _first(series, "Product Concentration (g/L)"), 0.10, failed
        )
    elif family == "yeast_ethanol":
        _require_peak(run_name, "Ethanol (g/L)", series, minimum=40.0 * derate, failed=failed)
        _require_peak(run_name, "Glycerol (g/L)", series, minimum=1.2 * derate, failed=failed)
        _require_peak(
            run_name, "Dry Cell Weight (g/L)", series, minimum=5.0 * derate, failed=failed
        )
        if _last(series, "Viability (%)") > _first(series, "Viability (%)"):
            warnings.append({"run_name": run_name, "check": "yeast_viability_decline"})
    elif family == "bacillus_secreted":
        _require_increase(run_name, "Product Concentration (g/L)", series, failed)
        _require_peak(
            run_name, "Protease Activity (AU/mL)", series, minimum=1.5 * derate, failed=failed
        )
        _require_peak(run_name, "Acetate (g/L)", series, minimum=2.0 * derate, failed=failed)
        if _last(series, "Product Concentration (g/L)") >= _peak(
            series, "Product Concentration (g/L)"
        ):
            warnings.append({"run_name": run_name, "check": "bacillus_no_late_titer_loss"})
    elif family == "penicillium_penicillin":
        _require_increase(run_name, "Penicillin (g/L)", series, failed)
        _require_peak(
            run_name, "Broth Viscosity (cP)", series, minimum=100.0 * derate, failed=failed
        )
        _require_less_than(
            run_name, "max_broth_viscosity", _peak(series, "Broth Viscosity (cP)"), 400.0, failed
        )


def _require_increase(
    run_name: str,
    metric: str,
    series: Series,
    failed: list[dict[str, Any]],
) -> None:
    if _last(series, metric) <= _first(series, metric):
        failed.append({"run_name": run_name, "metric": metric, "check": "expected_increase"})


def _require_peak(
    run_name: str,
    metric: str,
    series: Series,
    *,
    minimum: float,
    failed: list[dict[str, Any]],
) -> None:
    peak = max((value for _, value in series.get(metric, [])), default=0.0)
    if peak < minimum:
        failed.append(
            {
                "run_name": run_name,
                "metric": metric,
                "check": "expected_peak",
                "observed": peak,
                "minimum": minimum,
            }
        )


def _require_less_than(
    run_name: str,
    metric: str,
    value: float,
    maximum: float,
    failed: list[dict[str, Any]],
) -> None:
    if value > maximum:
        failed.append(
            {
                "run_name": run_name,
                "metric": metric,
                "check": "expected_less_than",
                "observed": value,
                "maximum": maximum,
            }
        )


def _peak(series: Series, metric: str) -> float:
    return max((value for _, value in series.get(metric, [])), default=0.0)


def _first(series: Series, metric: str) -> float:
    values = series.get(metric, [])
    return values[0][1] if values else 0.0


def _last(series: Series, metric: str) -> float:
    values = series.get(metric, [])
    return values[-1][1] if values else 0.0


def _normalized_family_svg(entries: list[dict[str, Any]], corpus: dict[str, Series]) -> str:
    width = 1240
    height = 980
    svg = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">'
        ),
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        (
            '<text x="32" y="42" font-size="24" font-weight="800" fill="#0f172a">'
            "Normalized Process-Family QA</text>"
        ),
        (
            '<text x="32" y="68" font-size="13" fill="#475569">'
            "Each panel normalizes time and value within a process family so shape, "
            "phase behavior, and byproduct signatures are easier to judge.</text>"
        ),
    ]
    grouped = _entries_by_family(entries)
    for idx, family in enumerate(FAMILY_ORDER):
        family_entries = grouped.get(family, [])
        if not family_entries:
            continue
        x = 46 + (idx % 2) * 600
        y = 110 + (idx // 2) * 285
        _append_family_panel(svg, x, y, family, family_entries, corpus)
    svg.append("</svg>")
    return "\n".join(svg)


def _entries_by_family(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        grouped[entry["model_key"]].append(entry)
    return grouped


def _append_family_panel(
    svg: list[str],
    x: int,
    y: int,
    family: str,
    entries: list[dict[str, Any]],
    corpus: dict[str, Series],
) -> None:
    width = 520
    height = 185
    svg.append(
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="#fff" stroke="#cbd5e1"/>'
    )
    for i in range(1, 4):
        yy = y + i * height / 4
        svg.append(
            f'<line x1="{x}" x2="{x + width}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="#e2e8f0"/>'
        )
    title = family.replace("_", " ")
    svg.append(
        f'<text x="{x}" y="{y - 12}" font-size="15" font-weight="700" '
        f'fill="#0f172a">{_esc(title)}</text>'
    )
    metrics = FAMILY_METRICS[family]
    for metric, color in metrics:
        low, high = _family_metric_bounds(entries, corpus, metric)
        if low is None or high is None:
            continue
        for entry in entries:
            normalized = _normalized_run_points(corpus[entry["run_name"]], metric, low, high)
            if not normalized:
                continue
            points = " ".join(
                f"{x + rel_t * width:.1f},{y + height - rel_v * height:.1f}"
                for rel_t, rel_v in normalized
            )
            svg.append(
                f'<polyline points="{points}" fill="none" stroke="{color}" '
                'stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round" opacity="0.78"/>'
            )
    _append_legend(svg, x, y, metrics)
    svg.append(f'<text x="{x}" y="{y + height + 24}" font-size="10" fill="#64748b">0</text>')
    svg.append(
        f'<text x="{x + width}" y="{y + height + 24}" font-size="10" text-anchor="end" '
        'fill="#64748b">relative process time</text>'
    )


def _family_metric_bounds(
    entries: list[dict[str, Any]],
    corpus: dict[str, Series],
    metric: str,
) -> tuple[float | None, float | None]:
    values: list[float] = []
    for entry in entries:
        values.extend(value for _, value in corpus[entry["run_name"]].get(metric, []))
    if not values:
        return None, None
    return min(values), max(values)


def _normalized_run_points(
    series: Series,
    metric: str,
    low: float,
    high: float,
) -> list[tuple[float, float]]:
    points = series.get(metric, [])
    if not points:
        return []
    duration = max(time_h for time_h, _ in points) or 1.0
    span = high - low if high > low else 1.0
    return [(time_h / duration, (value - low) / span) for time_h, value in points]


def _append_legend(
    svg: list[str],
    x: int,
    y: int,
    metrics: list[tuple[str, str]],
) -> None:
    lx = x + 10
    ly = y + 16
    row = 0
    for metric, color in metrics:
        label = SHORT_LABELS.get(metric, metric.replace(" (g/L)", ""))
        if lx + 52 + len(label) * 6 > x + 500 and row == 0:
            row = 1
            lx = x + 10
            ly = y + 33
        svg.append(f'<circle cx="{lx}" cy="{ly - 4}" r="4" fill="{color}"/>')
        svg.append(
            f'<text x="{lx + 8}" y="{ly}" font-size="10" fill="#334155">{_esc(label)}</text>'
        )
        lx += 38 + len(label) * 6


def _cannot_be_negative(metric: str) -> bool:
    lower = metric.lower()
    return any(token in lower for token in NON_NEGATIVE_TOKENS)


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


if __name__ == "__main__":
    main()
