import marimo

__generated_with = "0.26.1"
app = marimo.App()


@app.cell
def _():
    from itertools import pairwise

    import marimo as mo

    from app.services.balance.kernel import trapezoid_step
    from app.services.scientific_methods import evaluate
    from tests.test_scientific_methods import (
        GF07_MEAN,
        GF07_POINTS,
        GF07_RUN,
        GF07_SPEC,
        GF07_TIME_MEAN,
    )

    result = evaluate(GF07_SPEC, GF07_RUN)
    counts = result.accounting
    assert result.value == float(GF07_MEAN)
    assert counts.included == counts.total == len(GF07_POINTS)

    areas = [trapezoid_step(end - start, a, b) for (start, a), (end, b) in pairwise(GF07_POINTS)]
    hours = GF07_POINTS[-1][0] - GF07_POINTS[0][0]
    time_mean = sum(areas) / hours
    assert time_mean == GF07_TIME_MEAN

    if not mo.running_in_notebook():
        print(
            f"{result.method} = {result.value} g/L ({counts.included}/{counts.total} included)\n"
            f"Time-weighted mean with linear interpolation = {time_mean:g} g/L"
        )

    rows = "\n".join(f"| {hour:g} | {value:g} |" for hour, value in GF07_POINTS)
    mo.md(f"""
    # GF07 · What does `{result.method}` average?

    The evaluator includes {counts.included} of {counts.total} readings from one acquisition.
    Each has `good` quality and falls in the `all` window.

    | Hour | Concentration (g/L) |
    | ---: | ---: |
    {rows}

    **Mean of the observations.** Each reading counts once. The exact mean is
    **{GF07_MEAN} g/L**. The evaluator rounds once to {result.value} g/L.

    **Mean over time.** With straight lines between readings, the two intervals
    contribute {areas[0]:g} and {areas[1]:g} g·h/L. Dividing their sum by {hours:g} h
    gives **{time_mean:g} g/L**. The low reading has one third of the weight in the
    sample mean, even though the concentration reaches 10 g/L after just one hour
    and stays there for nine hours under this assumption.

    [Scalar method rules](../../docs/contracts/scientific-specifications.md#scalar-methods)
    """)
    return


if __name__ == "__main__":
    app.run()
