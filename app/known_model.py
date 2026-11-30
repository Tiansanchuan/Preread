"""Predict whether the user knows a word from its frequency rank.

Logistic regression on x = log10(rank), fitted by Newton's method. A default curve
(p = 0.5 at rank DEFAULT_MID) enters as weighted pseudo-samples, so a handful of
judgments can't swing the curve and separable data still has a finite fit.
"""
import math
from dataclasses import dataclass

DEFAULT_MID = 5000
DEFAULT_SLOPE = -4.0          # per decade of rank: p ≈ 0.94 at 1000, ≈ 0.08 at 20000
PRIOR_WEIGHT = 30             # total weight of the pseudo-samples
_PRIOR_RANKS = [round(100 * 500 ** (i / 9)) for i in range(10)]   # 100 … 50000, log-spaced


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    e = math.exp(z)
    return e / (1 + e)


@dataclass(frozen=True)
class Model:
    a: float
    b: float

    def p(self, rank: int) -> float | None:
        if not rank or rank <= 0:
            return None
        return _sigmoid(self.a + self.b * math.log10(rank))

    def midpoint(self) -> int:
        return round(10 ** (-self.a / self.b))


DEFAULT = Model(-DEFAULT_SLOPE * math.log10(DEFAULT_MID), DEFAULT_SLOPE)


def fit(samples) -> Model:
    """samples: iterable of (rank, known 0/1). Ranks ≤ 0 are ignored."""
    w0 = PRIOR_WEIGHT / len(_PRIOR_RANKS)
    data = [(math.log10(r), DEFAULT.p(r), w0) for r in _PRIOR_RANKS]
    data += [(math.log10(r), float(y), 1.0) for r, y in samples if r and r > 0]
    a, b = DEFAULT.a, DEFAULT.b
    for _ in range(50):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for x, y, w in data:
            p = _sigmoid(a + b * x)
            d, v = w * (p - y), w * p * (1 - p)
            g0 += d
            g1 += d * x
            h00 += v
            h01 += v * x
            h11 += v * x * x
        det = h00 * h11 - h01 * h01
        if det <= 1e-12:
            break
        da = (h11 * g0 - h01 * g1) / det
        db = (h00 * g1 - h01 * g0) / det
        a, b = a - da, b - db
        if abs(da) + abs(db) < 1e-8:
            break
    return Model(a, b)
