"""Feed records to the Lean interpreter and require one verdict per line."""

import subprocess


def check_records(family: str, good: dict[str, str], bad: dict[str, str]) -> None:
    """Require Lean to accept each live record and reject each damaged one."""
    lines = [*good.values(), *bad.values()]
    result = subprocess.run(
        ["lean", "-j1", "-DwarningAsError=true", "--run", "Check.lean", family],
        input="\n".join(lines) + "\n",
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    expected = ["accept"] * len(good) + ["reject"] * len(bad)
    failed = [
        f"{name} expected {want}, got {got}"
        for name, want, got in zip([*good, *bad], expected, result.stdout.splitlines(), strict=True)
        if want != got
    ]
    if failed:
        raise AssertionError("\n".join(failed))
