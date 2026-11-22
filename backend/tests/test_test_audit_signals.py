import textwrap
from pathlib import Path

from scripts.test_audit.signals import unexecuted_functions


def write(root: Path, relative: str, source: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source))


def test_unexecuted_functions_skip_stubs_and_executed_bodies(tmp_path):
    write(
        tmp_path,
        "app/mod.py",
        """
        def used(x):
            return x + 1

        def unused(x):
            y = x * 2
            return y

        class Thing:
            def method(self):
                def inner():
                    return 1
                return inner()

            def abstract(self):
                raise NotImplementedError
        """,
    )
    lines = (tmp_path / "app/mod.py").read_text().splitlines()
    used_body = lines.index("    return x + 1") + 1

    found = unexecuted_functions(tmp_path, {"app/mod.py": {used_body}})

    assert [(f.qualname, f.statements) for f in found] == [("unused", 2), ("Thing.method", 3)]
