"""Convex-hull membership from face inequalities and barycentric feasibility."""

from itertools import product

import numpy as np
from scipy.optimize import linprog
from scipy.spatial import ConvexHull

TOLERANCE = 1e-9


def _analytic_normals(points, family):
    dim = points.shape[1]
    axes = np.vstack([np.eye(dim), -np.eye(dim)])
    nonzero = np.count_nonzero(points, axis=1)
    if family == "cube" and np.count_nonzero(nonzero == dim) == 2**dim:
        return axes
    if family == "cuboctahedron" and np.count_nonzero(nonzero == 2) == 12:
        return np.vstack([axes, list(product((-1, 1), repeat=dim))])
    if family == "octagon" and np.count_nonzero(nonzero == 2) == 4:
        diagonal = points[nonzero == 2][0]
        ratio = 1 / abs(diagonal[0]) - 1
        octagon = [
            (a * x, b * y)
            for a, b in product((-1, 1), repeat=2)
            for x, y in ((1, ratio), (ratio, 1))
        ]
        return np.vstack([axes, octagon])
    return None


class Region:
    """Hull in its affine span with coordinates mapped to the original coded space."""

    def __init__(self, points, family="factorial"):
        self.points = np.unique(points, axis=0)
        dimension = points.shape[1]
        shifted = self.points - self.points[0]
        rank = np.linalg.matrix_rank(shifted, tol=TOLERANCE)
        self.origin = np.zeros(dimension)
        self.basis = np.eye(dimension)
        if rank < dimension:
            self.origin = self.points[0]
            self.basis = np.linalg.svd(shifted, full_matrices=False)[2][:rank].T
        self.coordinates = (self.points - self.origin) @ self.basis
        if rank >= 2:
            hull = ConvexHull(self.coordinates)
            self.simplices = hull.simplices
            self.normals, self.offsets = hull.equations[:, :-1], -hull.equations[:, -1]
        elif rank == 1:
            bounds = [self.coordinates[:, 0].argmin(), self.coordinates[:, 0].argmax()]
            self.simplices = np.array(bounds)[:, None]
            self.normals = np.array([[-1.0], [1.0]])
            self.offsets = (self.coordinates @ self.normals.T).max(axis=0)
        else:
            self.simplices = np.array([[0]])
            self.normals, self.offsets = np.empty((0, 0)), np.empty(0)
        normals = _analytic_normals(self.points, family) if rank == dimension else None
        if normals is not None:
            self.normals = normals / np.linalg.norm(normals, axis=1)[:, None]
            self.offsets = (self.coordinates @ self.normals.T).max(axis=0)

    def contains(self, points):
        """Check the hull's face inequalities and its affine span."""
        shifted = np.atleast_2d(points) - self.origin
        coordinates = shifted @ self.basis
        in_span = np.linalg.norm(shifted - coordinates @ self.basis.T, axis=1) <= TOLERANCE
        return in_span & (coordinates @ self.normals.T <= self.offsets + TOLERANCE).all(axis=1)

    def boundary(self, point):
        """Report whether a feasible point lies on the hull boundary."""
        if self.basis.shape[0] > self.basis.shape[1]:
            return True
        distances = self.offsets - ((point - self.origin) @ self.basis) @ self.normals.T
        return bool((abs(distances) <= TOLERANCE).any())


def lp_contains(region, point):
    """Check Euclidean signed facet slack by linear programming."""
    shifted = point - region.origin
    projected = shifted @ region.basis
    if np.linalg.norm(shifted - projected @ region.basis.T) > TOLERANCE:
        return False
    if not len(region.offsets):
        return True
    solved = linprog(
        [1.0],
        A_ub=-np.ones((len(region.offsets), 1)),
        b_ub=region.offsets - region.normals @ projected,
        bounds=[(None, None)],
        method="highs",
        options={"primal_feasibility_tolerance": 1e-10},
    )
    if not solved.success:
        raise ValueError(solved.message)
    return solved.fun <= TOLERANCE
