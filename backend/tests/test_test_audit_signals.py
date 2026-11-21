import textwrap
from pathlib import Path

from scripts.test_audit.signals import (
    duplicate_functions,
    frontend_without_assertions,
    static_test_signals,
    unexecuted_functions,
)


def write(root: Path, relative: str, source: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source))


def test_static_signals_flag_weak_tests_and_accept_helper_assertions(tmp_path):
    write(
        tmp_path,
        "tests/helpers.py",
        """
        def wait_for_ready(client):
            response = client.get("/ready")
            _require_ok(response)

        def _require_ok(response):
            assert response.status_code == 200
        """,
    )
    write(
        tmp_path,
        "tests/test_things.py",
        """
        import pytest
        from tests.helpers import wait_for_ready

        def test_helper_only(client):
            wait_for_ready(client)

        def test_nothing(client):
            client.get("/")

        def test_mock_only(sender):
            sender.send()
            sender.send.assert_called_once()
            assert sender.send.call_count == 1

        def test_raises():
            with pytest.raises(ValueError):
                int("x")

        def test_expect_style(page):
            expect_heading(page, "Runs")

        @pytest.mark.skip(reason="later")
        def test_skipped():
            pass

        @pytest.mark.xfail(sys.platform == "win32", reason="posix")
        def test_conditional_xfail():
            assert True

        class TestGroup:
            @pytest.mark.xfail(reason="bug")
            def test_xfailed(self):
                assert False

            def test_unittest_style(self):
                self.assertEqual(1, 1)
        """,
    )

    found = static_test_signals(tmp_path)

    flagged = {kind: [f.test.split("::", 1)[1] for f in items] for kind, items in found.items()}
    assert flagged == {
        "no_assertion": ["test_nothing"],
        "mock_only": ["test_mock_only"],
        "skipped": ["test_skipped", "TestGroup::test_xfailed"],
    }


def test_frontend_tests_without_expect_calls_are_listed():
    records = [
        {"id": "a::checks", "state": "pass", "assertions": 2},
        {"id": "a::empty", "state": "pass", "assertions": 0},
        {"id": "a::failing", "state": "fail", "assertions": 0},
    ]

    assert frontend_without_assertions(records) == ["a::empty"]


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


def test_duplicate_functions_match_renamed_locals_but_not_different_logic(tmp_path):
    body = """
        def {name}({a}: list[int], {b}: int) -> int:
            \"\"\"{doc}\"\"\"
            {t}: int = 0
            for {v} in {a}:
                if {v} > {b}:
                    {t} += {v}
            return {t}
        """
    write(
        tmp_path,
        "app/one.py",
        body.format(name="total", a="xs", b="floor", t="acc", v="x", doc="One."),
    )
    write(
        tmp_path,
        "scripts/two.py",
        body.format(name="sum_above", a="items", b="limit", t="s", v="i", doc="Two."),
    )
    write(
        tmp_path,
        "app/three.py",
        body.format(name="other", a="xs", b="floor", t="acc", v="x", doc="Three.").replace(
            " > ", " < "
        ),
    )

    groups = duplicate_functions(tmp_path)

    assert [[(f.file, f.qualname) for f in group] for group in groups] == [
        [("app/one.py", "total"), ("scripts/two.py", "sum_above")]
    ]
