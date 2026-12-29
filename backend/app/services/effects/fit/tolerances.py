"""Consolidated numerical tolerances for Effects fitting and surface search.

Every tolerance is tied to a measurement or conditioning bound rather than an exact-arithmetic
fallback. The κ <= 1e6 column-normalized SVD gate guards plain binary64 QR against severe
collinearity, with accuracy verified against NIST StRD reference suites.
"""

# Warn above κ = 100 (Belsley, Kuh, and Welsch, 1980); refuse above κ = 1e6 for binary64 QR.
CONDITION_WARNING_LIMIT = 100.0
CONDITION_REFUSAL_LIMIT = 1e6
# Treat residual SD <= 1e-9 * response spread as no measurable residual variation in a stratum.
ZERO_VARIANCE_RATIO = 1e-9
# Withhold a unit's standardized residual when 1 - h_ii <= 1e-9 (unit fixes its own cell).
LEVERAGE_ONE = 1e-9
# Coordinate match, leverage, stationary-point, ridge, and objective tolerances.
SUPPORT_TOLERANCE = 1e-9
PROJECTION_ZERO_TOLERANCE = 1e-12
COORDINATE_TOLERANCE = 1e-9
RIDGE_RELATIVE_TOLERANCE = 1e-9
OBJECTIVE_TIE_TOLERANCE = 1e-9
SETTING_TOLERANCE = 1e-6
