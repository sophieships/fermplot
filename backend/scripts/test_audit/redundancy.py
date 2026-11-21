"""Redundancy in one suite: unique units, a runtime-weighted set cover and coverage clusters."""

from __future__ import annotations

import heapq
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components

from scripts.test_audit.matrix import Suite

DURATION_FLOOR = 0.01
SIMILARITY_TOLERANCE = 1e-9


@dataclass
class Cover:
    """A greedy set cover of a suite's units.

    Attributes:
        keep: rows in the cover, protected rows first, then in pick order.
        remove: rows outside the cover.
        gains: units each kept row added when it was picked.
    """

    keep: list[int]
    remove: list[int]
    gains: dict[int, int]


@dataclass
class Cluster:
    """Tests whose coverage is near-identical, linked through pairs above the threshold."""

    members: list[int]
    min_similarity: float
    mean_similarity: float


def unit_document_frequency(suite: Suite) -> np.ndarray:
    """Return how many tests executed each unit."""
    return np.asarray(suite.matrix.sum(axis=0, dtype=np.int64)).ravel()


def unique_unit_counts(suite: Suite) -> np.ndarray:
    """Return, per test, the number of units no other test executed."""
    unique = (unit_document_frequency(suite) == 1).astype(np.int64)
    return suite.matrix.astype(np.int64) @ unique


def greedy_cover(suite: Suite) -> Cover:
    """Cover every unit: protected tests first, then most new units per second.

    Ties break on the test id, so the cover is deterministic.
    """
    matrix = suite.matrix
    indptr, indices = matrix.indptr, matrix.indices
    covered = np.zeros(matrix.shape[1], dtype=bool)
    cost = np.maximum(suite.durations, DURATION_FLOOR)
    keep: list[int] = []
    gains: dict[int, int] = {}

    def gain(row: int) -> int:
        return int(np.count_nonzero(~covered[indices[indptr[row] : indptr[row + 1]]]))

    for row in np.flatnonzero(suite.protected):
        gains[int(row)] = gain(row)
        covered[indices[indptr[row] : indptr[row + 1]]] = True
        keep.append(int(row))
    heap = []
    for row in np.flatnonzero(~suite.protected):
        new = gain(row)
        if new:
            heap.append((-new / cost[row], suite.ids[row], int(row)))
    heapq.heapify(heap)
    while heap:
        _, test_id, row = heapq.heappop(heap)
        new = gain(row)
        if not new:
            continue
        entry = (-new / cost[row], test_id, row)
        if heap and entry > heap[0]:
            heapq.heappush(heap, entry)
            continue
        gains[row] = new
        covered[indices[indptr[row] : indptr[row + 1]]] = True
        keep.append(row)
    kept = set(keep)
    remove = [row for row in range(len(suite.ids)) if row not in kept]
    return Cover(keep=keep, remove=remove, gains=gains)


def _weighted(suite: Suite) -> tuple[sp.csr_matrix, sp.csr_matrix, np.ndarray]:
    matrix = suite.matrix.astype(np.float64)
    frequency = unit_document_frequency(suite)
    idf = np.zeros(len(frequency))
    present = frequency > 0
    idf[present] = np.log(len(suite.ids) / frequency[present])
    weighted = (matrix @ sp.diags(idf)).tocsr()
    totals = np.asarray(weighted.sum(axis=1)).ravel()
    return weighted, matrix.T.tocsr(), totals


def _similarity(
    weighted: sp.csr_matrix, transposed: sp.csr_matrix, totals: np.ndarray, rows: np.ndarray
) -> np.ndarray:
    intersection = (weighted[rows] @ transposed).toarray()
    union = totals[rows, None] + totals[None, :] - intersection
    return np.divide(intersection, union, out=np.zeros_like(intersection), where=union > 0)


def similar_pairs(
    suite: Suite, threshold: float, block: int = 512
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return ``(i, j, similarity)`` for test pairs ``i < j`` at or above ``threshold``.

    Similarity is the IDF-weighted Jaccard index of the two tests' unit sets.
    """
    weighted, transposed, totals = _weighted(suite)
    count = len(suite.ids)
    found_i, found_j, found_s = [], [], []
    for start in range(0, count, block):
        rows = np.arange(start, min(start + block, count))
        similarity = _similarity(weighted, transposed, totals, rows)
        upper = np.arange(count)[None, :] > rows[:, None]
        local_i, cols = np.nonzero(upper & (similarity >= threshold - SIMILARITY_TOLERANCE))
        found_i.append(rows[local_i])
        found_j.append(cols)
        found_s.append(similarity[local_i, cols])
    if not found_i:
        return np.array([], int), np.array([], int), np.array([], float)
    return np.concatenate(found_i), np.concatenate(found_j), np.concatenate(found_s)


def clusters(suite: Suite, threshold: float) -> list[Cluster]:
    """Return connected components of the similar-pair graph, largest first."""
    first, second, _ = similar_pairs(suite, threshold)
    count = len(suite.ids)
    graph = sp.coo_matrix((np.ones(len(first)), (first, second)), shape=(count, count))
    _, labels = connected_components(graph, directed=False)
    sizes = np.bincount(labels, minlength=count) if count else np.array([], int)
    weighted, _, totals = _weighted(suite)
    found = []
    for label in np.flatnonzero(sizes >= 2):
        members = np.flatnonzero(labels == label)
        intersection = (weighted[members] @ suite.matrix[members].T.astype(np.float64)).toarray()
        union = totals[members, None] + totals[None, members] - intersection
        similarity = np.divide(
            intersection, union, out=np.zeros_like(intersection), where=union > 0
        )
        pair_values = similarity[np.triu_indices(len(members), k=1)]
        found.append(
            Cluster(
                members=[int(m) for m in members],
                min_similarity=float(pair_values.min()),
                mean_similarity=float(pair_values.mean()),
            )
        )
    found.sort(key=lambda cluster: (-len(cluster.members), suite.ids[cluster.members[0]]))
    return found


def ranked_candidates(suite: Suite, cover: Cover, found: list[Cluster]) -> list[tuple[int, int]]:
    """Return ``(row, cluster index or -1)`` for removal candidates, longest first."""
    cluster_of = {row: index for index, cluster in enumerate(found) for row in cluster.members}
    rows = sorted(cover.remove, key=lambda row: (-suite.durations[row], suite.ids[row]))
    return [(row, cluster_of.get(row, -1)) for row in rows]
