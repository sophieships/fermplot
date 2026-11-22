import asyncio
import importlib
import sys
import textwrap
import uuid

import pytest

from scripts.test_audit.mutation.extreme import function_variants
from scripts.test_audit.mutation.swap import MutantError, Swapper


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    """Import a throwaway module written from source; return it with its file name and source."""
    monkeypatch.syspath_prepend(str(tmp_path))
    loaded = []

    def load(source):
        name = f"synthetic_{uuid.uuid4().hex}"
        path = tmp_path / f"{name}.py"
        path.write_text(textwrap.dedent(source))
        loaded.append(name)
        return importlib.import_module(name), path.name, path.read_text()

    yield load
    for name in loaded:
        sys.modules.pop(name, None)


def under_each(swapper, mutants, probe):
    observed = []
    for mutant in mutants:
        activation = swapper.activate(mutant)
        try:
            observed.append(_outcome(probe))
        finally:
            activation.restore()
    return observed


def _outcome(probe):
    try:
        return probe()
    except Exception as exc:  # noqa: BLE001 - the exception type is the observation
        return type(exc)


def mutants_of(file, source, function):
    return [m for f in function_variants(file, source) if f.qualname == function for m in f.mutants]


def test_a_mutant_reaches_every_reference_and_restore_undoes_it(synthetic, tmp_path):
    module, file, source = synthetic("""
        def at_least(a, b):
            return a >= b
    """)
    alias = module.at_least
    swapper = Swapper(tmp_path)

    observed = under_each(swapper, mutants_of(file, source, "at_least"), lambda: alias(1, 1))

    assert observed == [None]
    assert alias(1, 1) is True
    assert module.at_least(2, 1) is True


def test_a_method_calling_super_mutates_and_still_reaches_its_parent(synthetic, tmp_path):
    module, file, source = synthetic("""
        class Base:
            def size(self):
                return 10


        class Child(Base):
            def size(self):
                return super().size() + 1
    """)
    swapper = Swapper(tmp_path)

    observed = under_each(
        swapper, mutants_of(file, source, "Child.size"), lambda: module.Child().size()
    )

    assert observed == [None]
    assert module.Child().size() == 11


def test_a_retained_function_from_an_older_body_keeps_its_code(synthetic, tmp_path):
    module, file, source = synthetic("""
        def bump(value):
            return value + 1000
    """)
    stale = module.bump
    updated = source.replace("1000", "20000")
    (tmp_path / file).write_text(updated)
    importlib.reload(module)
    swapper = Swapper(tmp_path)

    observed = under_each(
        swapper, mutants_of(file, updated, "bump"), lambda: (stale(3), module.bump(3))
    )

    assert observed == [(1003, None)]


def test_caches_stacked_over_other_decorators_are_cleared_on_apply_and_on_restore(
    synthetic, tmp_path
):
    module, file, source = synthetic("""
        import functools


        def logged(fn):
            @functools.wraps(fn)
            def wrapper(*args):
                return fn(*args)
            return wrapper


        @functools.cache
        @logged
        def double(x):
            return x * 2


        class Shapes:
            @staticmethod
            @functools.cache
            @logged
            def area(side):
                return side * side
    """)

    def probe():
        return module.double(2), module.Shapes.area(3)

    assert probe() == (4, 9)
    swapper = Swapper(tmp_path)

    doubles = under_each(swapper, mutants_of(file, source, "double"), probe)
    areas = under_each(swapper, mutants_of(file, source, "Shapes.area"), probe)

    assert doubles == [(None, 9)]
    assert areas == [(4, None)]
    assert probe() == (4, 9)


def test_cached_results_are_cleared_on_apply_and_on_restore(synthetic, tmp_path):
    module, file, source = synthetic("""
        import functools


        @functools.lru_cache
        def double(x):
            return x * 2
    """)
    assert module.double(2) == 4
    swapper = Swapper(tmp_path)

    observed = under_each(swapper, mutants_of(file, source, "double"), lambda: module.double(2))

    assert observed == [None]
    assert module.double(2) == 4


def test_properties_static_and_class_methods_are_mutated(synthetic, tmp_path):
    module, file, source = synthetic("""
        class Box:
            @property
            def full(self):
                return True

            @staticmethod
            def limit():
                return 5

            @classmethod
            def label(cls):
                return cls.__name__ == "Box"
    """)
    swapper = Swapper(tmp_path)

    def probe():
        return (module.Box().full, module.Box.limit(), module.Box.label())

    mutants = [m for f in function_variants(file, source) for m in f.mutants]

    observed = under_each(swapper, mutants, probe)

    assert sorted(observed, key=repr) == [(None, 5, True), (True, 5, None), (True, None, True)]
    assert probe() == (True, 5, True)


def test_bool_functions_get_both_constant_returns(synthetic, tmp_path):
    module, file, source = synthetic("""
        def is_even(n) -> bool:
            return n % 2 == 0
    """)
    (function,) = function_variants(file, source)

    observed = under_each(Swapper(tmp_path), function.mutants, lambda: module.is_even(2))

    assert sorted(observed) == [False, True]


def test_variants_match_what_the_function_returns(synthetic, tmp_path):
    module, file, source = synthetic("""
        def names() -> list[str]:
            return ["a"]


        def numbers():
            yield 1
            yield 2


        def record(log: list) -> None:
            log.append(1)


        async def fetch() -> int:
            return 5
    """)
    swapper = Swapper(tmp_path)
    variants = {f.qualname: f.mutants for f in function_variants(file, source)}
    log = []

    assert sorted(map(repr, under_each(swapper, variants["names"], module.names))) == ["None", "[]"]
    assert under_each(swapper, variants["numbers"], lambda: list(module.numbers())) == [[]]
    under_each(swapper, variants["record"], lambda: module.record(log))
    assert log == []
    assert set(under_each(swapper, variants["fetch"], lambda: asyncio.run(module.fetch()))) == {
        None,
        0,
    }


def test_functions_with_nothing_to_replace_get_no_variants():
    source = textwrap.dedent('''
        import abc
        from typing import Protocol, overload


        class Shape(abc.ABC):
            @abc.abstractmethod
            def area(self):
                return 0


        class Sized(Protocol):
            def size(self) -> int:
                return 0


        @overload
        def parse(value: int) -> int:
            return value


        def documented():
            """Only a docstring."""


        def ellipsis():
            ...


        def unfinished():
            raise NotImplementedError("later")


        def real(value):
            return value * 2
    ''')

    assert [f.qualname for f in function_variants("shapes.py", source)] == ["real"]


def test_a_source_that_no_longer_matches_the_loaded_code_is_refused(synthetic, tmp_path):
    module, file, source = synthetic("""
        def add(a, b):
            return a + b
    """)
    mutant = mutants_of(file, source, "add")[0]
    (tmp_path / file).write_text(source.replace("return a + b", "return b + a"))

    with pytest.raises(MutantError):
        Swapper(tmp_path).activate(mutant)
    assert module.add(1, 2) == 3


def test_functions_calling_an_imported_module_match_their_loaded_code(synthetic, tmp_path):
    module, file, source = synthetic("""
        import math


        def finite(value):
            return math.isfinite(value)
    """)
    swapper = Swapper(tmp_path)

    observed = under_each(swapper, mutants_of(file, source, "finite"), lambda: module.finite(1.0))

    assert observed == [None]
