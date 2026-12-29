"""Consolidated numerical tolerances for Effects fitting and surface search.

Every tolerance is tied to a measurement or conditioning bound rather than an exact-arithmetic
fallback. The κ <= 1e6 column-normalized SVD gate keeps plain binary64 QR accurate to
<= 1e-9 relative error on coefficients, standard errors, and leverage.
"""

# Warn above κ = 100: collinearity inflates standard errors (Belsley, Kuh, and Welsch, 1980).
CONDITION_WARNING_LIMIT = 100.0

# Refuse above κ = 1e6: keeps binary64 QR error/SE and leverage within 1e-9.
CONDITION_REFUSAL_LIMIT = 1e6

# Treat residual SD <= 1e-9 * response spread as no measurable residual variation in a stratum.
ZERO_VARIANCE_RATIO = 1e-9

# Withhold a unit's standardized residual when 1 - h_ii <= 1e-9 (unit fixes its own cell).
LEVERAGE_ONE = 1e-9

# Coordinate match and leverage boundary tolerance, safely above QR error at κ <= 1e6.
SUPPORT_TOLERANCE = 1e-9

# Suppress numerical projection/aliasing noise relative to source norm or singular value.
PROJECTION_ZERO_TOLERANCE = 1e-12

# Canonical stationary-point range check and curvature ridge detection relative to surface scale.
COORDINATE_TOLERANCE = 1e-9
RIDGE_RELATIVE_TOLERANCE = 1e-9

# SLSQP optimum tie-breaking on scaled objective and coded coordinates.
OBJECTIVE_TIE_TOLERANCE = 1e-9
SETTING_TOLERANCE = 1e-6
