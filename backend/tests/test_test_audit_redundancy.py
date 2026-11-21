import numpy as np

from scripts.test_audit.matrix import frontend_suite
from scripts.test_audit.redundancy import (
    clusters,
    greedy_cover,
    ranked_candidates,
    unique_unit_counts,
)


def suite_of(tests: dict[str, tuple[float, list[str]]], protected: set[str] = frozenset()):
    suite = frontend_suite(
        [
            {"id": test_id, "state": "pass", "duration_ms": seconds * 1000, "units": units}
            for test_id, (seconds, units) in tests.items()
        ]
    )
    suite.protected |= np.array([test_id in protected for test_id in suite.ids])
    return suite


def kept_and_removed(suite):
    cover = greedy_cover(suite)
    return {suite.ids[r] for r in cover.keep}, {suite.ids[r] for r in cover.remove}


def test_cover_keeps_unique_arc_and_drops_exact_duplicate():
    suite = suite_of(
        {
            "broad": (1.0, ["u1", "u2", "u3"]),
            "copy": (1.0, ["u1", "u2", "u3"]),
            "edge": (5.0, ["u1", "u4"]),
        }
    )

    kept, removed = kept_and_removed(suite)

    assert kept == {"broad", "edge"}
    assert removed == {"copy"}
    assert unique_unit_counts(suite).tolist() == [0, 0, 1]


def test_cover_prefers_cheaper_test_for_the_same_units():
    suite = suite_of({"slow": (3.0, ["u1", "u2"]), "fast": (0.1, ["u1", "u2"])})

    kept, removed = kept_and_removed(suite)

    assert kept == {"fast"}
    assert removed == {"slow"}


def test_protected_test_is_never_removed_even_when_redundant():
    suite = suite_of(
        {"wide": (0.1, ["u1", "u2", "u3"]), "core_subset": (2.0, ["u1"])},
        protected={"core_subset"},
    )

    kept, removed = kept_and_removed(suite)

    assert "core_subset" in kept
    assert removed == set()


def test_clusters_group_near_duplicates_and_not_unrelated_tests():
    shared = [f"s{i}" for i in range(20)]
    suite = suite_of(
        {
            "near_a": (1.0, [*shared, "a"]),
            "near_b": (2.0, [*shared, "b"]),
            "near_c": (0.5, shared),
            "other_x": (1.0, ["x1", "x2", "x3"]),
            "other_y": (1.0, ["y1", "y2"]),
        }
    )

    found = clusters(suite, 0.85)

    assert [[suite.ids[m] for m in cluster.members] for cluster in found] == [
        ["near_a", "near_b", "near_c"]
    ]
    assert found[0].min_similarity < 0.85
    assert found[0].min_similarity < found[0].mean_similarity < 1.0


def test_candidates_rank_longest_first_with_their_cluster():
    shared = [f"s{i}" for i in range(10)]
    suite = suite_of(
        {
            "keep_me": (0.1, shared),
            "dup_slow": (4.0, shared),
            "dup_fast": (1.0, shared),
            "lonely": (1.0, ["z"]),
            "subset": (9.0, ["z"]),
        }
    )
    cover = greedy_cover(suite)

    ranked = ranked_candidates(suite, cover, clusters(suite, 0.9))

    names = [(suite.ids[row], cluster >= 0) for row, cluster in ranked]
    assert names == [("subset", True), ("dup_slow", True), ("dup_fast", True)]
