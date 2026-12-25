"""Reference leverage calculations on stored model rows and original inputs."""

from decimal import Decimal as D
from decimal import localcontext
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


def decimal_leverage(rows, row):
    """Second oracle: modified Gram-Schmidt twice in 120-digit decimal."""
    with localcontext(prec=120):

        def dec(v):
            return D(F(v).numerator) / D(F(v).denominator)

        q = [[dec(r[j]) for r in rows] for j in range(3)]
        y, total = [dec(v) for v in row], D(0)
        for j in range(3):
            for i in list(range(j)) * 2:
                c = sum(u * v for u, v in zip(q[i], q[j]))
                q[j] = [v - c * u for u, v in zip(q[i], q[j])]
                y[j] -= c * y[i]
            norm = sum(v * v for v in q[j]).sqrt()
            q[j], y[j] = [v / norm for v in q[j]], y[j] / norm
            total += y[j] ** 2
        return total


def physical_excess(points, a, b):
    """Use the original units to check a second calculation on coded rows."""
    plain = [(1, int(u), int(v)) for u, v in points]
    top = max(decimal_leverage(plain, r) for r in set(plain))
    return F(decimal_leverage(plain, (1, F(a), F(b)))) / (F(top) * LIMIT) - 1
