"""Tests for the scientific version gate (scripts/check_scientific_versions.py)."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_scientific_versions.py"
SPEC = importlib.util.spec_from_file_location("check_scientific_versions", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_scientific_versions = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_scientific_versions
SPEC.loader.exec_module(check_scientific_versions)

EVALUATOR = "backend/app/services/scientific_methods.py"
RESOLVER = "backend/app/services/retained_execution.py"
CASE = "backend/tests/fixtures/scientific_regression/rate-contracts.json"
BALANCE_CASE = "backend/tests/fixtures/scientific_regression/balance-formation.json"
BALANCE_RESOLVER = "backend/app/services/balance/retained/resolve.py"
BALANCE_METHODS = "backend/app/services/balance/evaluator/methods.py"


def _case(
    value="0x1p+0", *, digest="aa", ingested=3, extra_response=False, source="cc", fit="linear"
):
    responses = {
        "linear-rate": {
            "spec": {"fit": fit},
            "prepared_input_digest": digest,
            "result": {"value": value},
        },
    }
    if extra_response:
        responses["log-rate"] = {"prepared_input_digest": "bb", "result": {"value": "0x1p+1"}}
    return json.dumps(
        {
            "case": "rate-contracts",
            "sources": [{"sha256": source}],
            "ingestion": {"measurements": ingested},
            "catalogue": {"seed": ingested},
            "responses": responses,
            "reads": {"responses": {"linear-rate": ingested}},
        }
    )


def _balance_case(value="0x1.d99999999999ap+2", *, digest="aa"):
    return json.dumps(
        {
            "case": "balance-formation",
            "sources": [{"sha256": "cc"}],
            "responses": {
                "formation": {
                    "spec": {"schema_version": 2, "calculation": {"method": "net_formation:v1"}},
                    "prepared_input_digest": digest,
                    "result": {"value": value},
                },
            },
        }
    )


def _methods(formation=1, yield_=1):
    return (
        "BALANCE_METHODS: dict = {\n"
        f'    "net_formation:v1": BalanceMethodDefinition({formation}),\n'
        f'    "yield:v1": BalanceMethodDefinition(version={yield_}),\n'
        "}\n"
    )


BASE_FILES = {
    EVALUATOR: '"""Evaluator."""\nEVALUATOR_VERSION = 2\n',
    RESOLVER: '"""Resolver."""\nRESOLVER_VERSION: int = 7\n',
    CASE: _case(),
    BALANCE_RESOLVER: "BALANCE_RESOLVER_VERSION = 1\n",
    BALANCE_METHODS: _methods(),
    BALANCE_CASE: _balance_case(),
    "backend/tests/fixtures/scientific_regression/profile.json": '{"cases": []}',
}


class FilesTree(check_scientific_versions.Tree):
    """A side of the comparison read from a mapping of paths to text instead of git."""

    def __init__(self, ref: str, files: dict[str, str]):
        super().__init__(Path(), ref)
        object.__setattr__(self, "files", files)

    def read(self, path: str) -> str | None:
        return self.files.get(path)

    def baseline_paths(self) -> list[str]:
        prefix = f"{check_scientific_versions.BASELINES}/"
        return sorted(
            path for path in self.files if path.startswith(prefix) and path.endswith(".json")
        )


class Comparison:
    """The gate's decision over two in-memory trees; ``repository`` covers how git supplies them."""

    def __init__(self) -> None:
        self.head = dict(BASE_FILES)

    def commit(self, files: dict[str, str]) -> None:
        self.head.update(files)

    def check(self) -> int:
        return check_scientific_versions.main(["--base-ref", "main"])


class Repository:
    def __init__(self, root: Path):
        self.root = root
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "ci@example.test")
        self.git("config", "user.name", "ci")
        self.commit(BASE_FILES)
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def write(self, files: dict[str, str]) -> None:
        for relative, text in files.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self, files: dict[str, str]) -> str:
        self.write(files)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def check(self) -> int:
        return check_scientific_versions.main(["--root", str(self.root), "--base-ref", "main"])


@pytest.fixture
def repository(tmp_path, monkeypatch):
    for name in ("EVENT_NAME", "PR_BASE_SHA", "PR_HEAD_SHA"):
        monkeypatch.delenv(name, raising=False)
    return Repository(tmp_path)


@pytest.fixture
def comparison(monkeypatch):
    compared = Comparison()
    monkeypatch.setattr(
        check_scientific_versions,
        "sides",
        lambda *_: (FilesTree("base", BASE_FILES), FilesTree("head", compared.head)),
    )
    return compared


def test_a_changed_result_with_the_same_versions_fails_and_names_the_evaluator(repository, capsys):
    repository.commit({CASE: _case("0x1p+2")})

    assert repository.check() == 1
    error = capsys.readouterr().err
    assert "rate-contracts/linear-rate" in error
    assert f"bump EVALUATOR_VERSION ({EVALUATOR})" in error


def test_a_changed_resolved_input_names_the_resolver(comparison, capsys):
    comparison.commit({CASE: _case("0x1p+2", digest="dd")})

    assert comparison.check() == 1
    assert f"bump RESOLVER_VERSION ({RESOLVER})" in capsys.readouterr().err


@pytest.mark.parametrize(
    "other_bump",
    [
        {},
        {BALANCE_METHODS: _methods(yield_=2)},
        {BALANCE_RESOLVER: "BALANCE_RESOLVER_VERSION = 2\n"},
        {EVALUATOR: "EVALUATOR_VERSION = 3\n"},
    ],
    ids=["none", "other-method", "balance-resolver", "v1-evaluator"],
)
def test_changed_balance_result_requires_its_method_bump(comparison, capsys, other_bump):
    comparison.commit({BALANCE_CASE: _balance_case("0x1p+3"), **other_bump})

    assert comparison.check() == 1
    error = capsys.readouterr().err
    assert "balance-formation/formation" in error
    assert f"bump net_formation:v1 ({BALANCE_METHODS})" in error

    comparison.commit({BALANCE_METHODS: _methods(formation=2)})
    assert comparison.check() == 0


@pytest.mark.parametrize("value", ["0x1.d99999999999ap+2", "0x1p+3"])
def test_changed_balance_inputs_require_the_balance_resolver_bump(comparison, capsys, value):
    comparison.commit(
        {BALANCE_CASE: _balance_case(value, digest="dd"), BALANCE_METHODS: _methods(formation=2)}
    )

    assert comparison.check() == 1
    assert f"bump BALANCE_RESOLVER_VERSION ({BALANCE_RESOLVER})" in capsys.readouterr().err

    comparison.commit({BALANCE_RESOLVER: "BALANCE_RESOLVER_VERSION = 2\n"})
    assert comparison.check() == 0


def test_balance_bumps_do_not_release_v1_changes(comparison, capsys):
    comparison.commit(
        {
            CASE: _case("0x1p+2"),
            BALANCE_METHODS: _methods(formation=2),
            BALANCE_RESOLVER: "BALANCE_RESOLVER_VERSION = 2\n",
        }
    )

    assert comparison.check() == 1
    assert f"bump EVALUATOR_VERSION ({EVALUATOR})" in capsys.readouterr().err


def test_an_uncommitted_change_fails_too(repository):
    repository.write({CASE: _case("0x1p+2")})

    assert repository.check() == 1


@pytest.mark.parametrize(
    "bump",
    [
        {EVALUATOR: '"""Evaluator."""\nEVALUATOR_VERSION = 3\n'},
        {RESOLVER: '"""Resolver."""\nRESOLVER_VERSION: int = 8\n'},
    ],
    ids=["evaluator", "resolver"],
)
def test_a_changed_result_with_a_bumped_version_passes(comparison, bump):
    comparison.commit({CASE: _case("0x1p+2"), **bump})

    assert comparison.check() == 0


@pytest.mark.parametrize("digest", ["aa", "dd"], ids=["result", "resolved-input"])
@pytest.mark.parametrize(
    ("path", "name", "base_version"),
    [(EVALUATOR, "EVALUATOR_VERSION", 2), (RESOLVER, "RESOLVER_VERSION", 7)],
    ids=["evaluator", "resolver"],
)
def test_only_a_forward_version_releases_a_changed_response(
    comparison, capsys, path, name, base_version, digest
):
    comparison.commit(
        {CASE: _case("0x1p+2", digest=digest), path: f"{name} = {base_version - 1}\n"}
    )

    assert comparison.check() == 1
    assert "rate-contracts/linear-rate" in capsys.readouterr().err

    comparison.commit({path: f"{name} = {base_version + 1}\n"})
    assert comparison.check() == 0


def test_an_unreadable_base_version_does_not_release_a_changed_response(
    comparison, monkeypatch, capsys
):
    monkeypatch.setitem(BASE_FILES, EVALUATOR, "EVALUATOR_VERSION = current()\n")
    comparison.commit({CASE: _case("0x1p+2")})

    assert comparison.check() == 1
    assert "rate-contracts/linear-rate" in capsys.readouterr().err

    comparison.commit({RESOLVER: "RESOLVER_VERSION = 8\n"})
    assert comparison.check() == 0


@pytest.mark.parametrize("literal", ["b'3'", "'3'", "True"])
def test_a_non_integer_evaluator_version_cannot_release_result_changes(comparison, capsys, literal):
    comparison.commit({CASE: _case("0x1p+2"), EVALUATOR: f"EVALUATOR_VERSION = {literal}\n"})

    assert comparison.check() == 1
    assert "cannot read EVALUATOR_VERSION" in capsys.readouterr().err


def test_a_new_case_and_a_new_response_pass(repository):
    repository.commit(
        {
            CASE: _case(extra_response=True),
            "backend/tests/fixtures/scientific_regression/edge-contracts.json": _case("0x1p+5"),
        }
    )

    assert repository.check() == 0


@pytest.mark.parametrize(
    "inputs", [{"source": "ee"}, {"fit": "log"}], ids=["source", "response-spec"]
)
def test_a_response_whose_inputs_changed_is_skipped_like_a_new_one(comparison, inputs):
    comparison.commit({CASE: _case("0x1p+2", digest="dd", **inputs)})

    assert comparison.check() == 0


def test_the_sections_no_version_describes_may_change(comparison):
    comparison.commit({CASE: _case(ingested=4)})

    assert comparison.check() == 0


def test_an_unchanged_branch_passes(repository):
    repository.commit({"README.md": "prose\n"})

    assert repository.check() == 0


def test_a_version_the_check_cannot_read_fails(comparison, capsys):
    comparison.commit({EVALUATOR: '"""Evaluator."""\nEVALUATOR_VERSION = current()\n'})

    assert comparison.check() == 1
    assert "cannot read EVALUATOR_VERSION" in capsys.readouterr().err


def test_a_hosted_run_does_not_count_a_bump_main_made(repository, monkeypatch, capsys):
    head = repository.commit({CASE: _case("0x1p+2")})
    repository.git("checkout", "-q", "main")
    base = repository.commit({EVALUATOR: '"""Evaluator."""\nEVALUATOR_VERSION = 3\n'})
    repository.git("merge", "-q", "--no-ff", "-m", "merge", "feature")
    monkeypatch.setenv("EVENT_NAME", "pull_request")
    monkeypatch.setenv("PR_BASE_SHA", base)
    monkeypatch.setenv("PR_HEAD_SHA", head)

    assert repository.check() == 1
    assert "rate-contracts/linear-rate" in capsys.readouterr().err
