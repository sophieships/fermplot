import sys

import pytest

from scripts.test_audit.mutation_floor import main

pytestmark = pytest.mark.tooling


@pytest.mark.parametrize(
    ("floor", "output", "fails"),
    [
        ("60", "Mutation score 6/10 (60.00%), floor 60%\n", False),
        ("61", "Mutation score 6/10 (60.00%), floor 61%\n", True),
    ],
)
def test_mutation_floor_counts_only_kills(tmp_path, monkeypatch, capsys, floor, output, fails):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["mutation_floor", floor])
    (tmp_path / "mutants").mkdir()
    (tmp_path / "mutants/mutmut-cicd-stats.json").write_text(
        '{"killed": 6, "total": 10, "survived": 2, "no_tests": 1, "timeout": 1}'
    )

    if fails:
        with pytest.raises(SystemExit, match="Mutation score is below the floor"):
            main()
    else:
        main()

    assert capsys.readouterr().out == output
