"""Compute leverage from supplied model rows by exact rational elimination."""

from fractions import Fraction as F

LIMIT = 1 + F(1, 10**9)


class Oracle:
    def __init__(self, x):
        rows = [[F(v) for v in r] for r in x.tolist()]
        p = range(len(rows[0]))
        self.gram = [[sum(r[i] * r[j] for r in rows) for j in p] for i in p]
        self.h = [self.leverage(r) for r in rows]
        self.top = max(self.h)

    def leverage(self, row):
        row = [F(v) for v in row]
        a = [g + [v] for g, v in zip(self.gram, row)]
        for i in range(len(a)):
            k = next(r for r in range(i, len(a)) if a[r][i])
            a[i], a[k] = a[k], a[i]
            a[i] = [v / a[i][i] for v in a[i]]
            for r in range(len(a)):
                if r != i and a[r][i]:
                    a[r] = [v - a[r][i] * w for v, w in zip(a[r], a[i])]
        return sum(v * r[-1] for v, r in zip(row, a))

    def hidden(self, row):
        return self.leverage(row) > self.top * LIMIT
