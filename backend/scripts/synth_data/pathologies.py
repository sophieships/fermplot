"""Deterministic pathology transforms for quality-rule fixtures."""

from __future__ import annotations

from scripts.synth_data.models import ExpectedFlag, PathologySpec, SamplePoint


def apply_pathologies(
    series: dict[str, list[SamplePoint]],
    specs: list[PathologySpec],
) -> list[ExpectedFlag]:
    """Apply pathologies to sampled series and return expected validation flags."""
    expected: list[ExpectedFlag] = []
    for spec in specs:
        points = series.get(spec.metric, [])
        if not points:
            continue
        if spec.kind == "spike":
            point = min(points, key=lambda row: abs(row.time_h - spec.start_h))
            if point.value is None:
                raise ValueError(
                    f"Cannot spike a missing {spec.metric} reading at {point.time_h} h"
                )
            point.value += spec.magnitude if spec.magnitude is not None else 30.0
            expected.append(
                ExpectedFlag(
                    metric=spec.metric,
                    rule=spec.expected_rule or "spike",
                    time_hours=point.time_h,
                )
            )
        elif spec.kind == "flatline":
            value = spec.value if spec.value is not None else points[0].value
            end_h = spec.start_h + spec.duration_h
            for point in points:
                if spec.start_h <= point.time_h <= end_h:
                    point.value = value
            expected.append(
                ExpectedFlag(
                    metric=spec.metric,
                    rule=spec.expected_rule or "flatline",
                    start_h=spec.start_h,
                    end_h=end_h,
                )
            )
        elif spec.kind == "warmup":
            end_h = spec.start_h + spec.duration_h
            for point in points:
                if spec.start_h <= point.time_h <= end_h:
                    progress = (point.time_h - spec.start_h) / max(spec.duration_h, 1e-9)
                    point.value = 20.0 + progress * 17.0
            expected.append(
                ExpectedFlag(
                    metric=spec.metric,
                    rule=spec.expected_rule or "warmup",
                    start_h=spec.start_h,
                    end_h=end_h,
                )
            )
        elif spec.kind in {"impossible", "range_excursion"}:
            end_h = spec.start_h + spec.duration_h
            candidates = [p for p in points if spec.start_h <= p.time_h <= end_h]
            if not candidates:
                candidates = [min(points, key=lambda row: abs(row.time_h - spec.start_h))]
            for point in candidates:
                point.value = spec.value if spec.value is not None else point.value
            rule = spec.expected_rule or ("impossible" if spec.kind == "impossible" else "range")
            if len(candidates) == 1:
                expected.append(
                    ExpectedFlag(metric=spec.metric, rule=rule, time_hours=candidates[0].time_h)
                )
            else:
                expected.append(
                    ExpectedFlag(
                        metric=spec.metric,
                        rule=rule,
                        start_h=candidates[0].time_h,
                        end_h=candidates[-1].time_h,
                    )
                )
        elif spec.kind == "offset":
            if spec.magnitude is None:
                raise ValueError("offset pathology requires a magnitude")
            end_h = spec.start_h + spec.duration_h
            for point in points:
                if spec.start_h <= point.time_h <= end_h and point.value is not None:
                    point.value += spec.magnitude
        elif spec.kind == "dropout":
            end_h = spec.start_h + spec.duration_h
            for point in points:
                if spec.start_h <= point.time_h <= end_h:
                    point.value = None
    return expected
