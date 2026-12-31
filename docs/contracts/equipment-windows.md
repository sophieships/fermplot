# Equipment windows

Use the [scale descriptor equations](../scientific-methods.md) for both the
run endpoint and a saved window. The endpoint keeps its original assumptions.
For a window, apply the equations at each agitation or gas flow reading on its
own clock. Sum the ungassed powers of independently acting impellers of equal
diameter. Flow per volume retains the stated gas reference. Gas velocity
needs the vessel temperature and absolute pressure.

Flag power when the minimum impeller Reynolds number is 10,000 or less
(McCabe, Smith and Harriott, *Unit Operations of Chemical Engineering*, 5th ed.,
p. 253, baffled tanks). If the Reynolds number is unavailable, flag the
unverified regime.

Use the measured density and viscosity, or labeled water defaults when a
channel is absent. The window can specify viscosity, pressure and fixed working
volume. Only join inputs that share a native clock or have a declared alignment.
For supporting traces, match readings by time or interpolate linearly
between measured neighbors within four median sampling intervals. An unavailable
input removes only that derived reading. Count the omitted readings separately
for each descriptor with at least one usable reading. With no usable readings,
report the reason and a skipped count of zero.
Negative speeds or flows and duplicated primary timestamps
invalidate that series, including ties at either bracketing time.
Withhold a mean if either edge lacks support or a span between retained
readings exceeds four times the original median interval.

Clip each derived trace at the window edges by linear interpolation, then divide
its [trapezoidal integral](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.trapezoid.html)
by the elapsed time. With 576, 4,608 and 4,608 W/m³ at hours 0, 1 and 4 the mean
is `[(576 + 4608)/2 + 3 × 4608]/4 = 4104 W/m³`. With readings of 576 at hours
0 and 1, a missing speed at 2, and 4,608 at hours 3 through 6, the result is
`[576 + (576 + 4608) + 3 × 4608]/6 = 3264 W/m³`. Interpolating speed before
computing power would change that answer.

Compare shows equipment results from the run revision and catalog fingerprint
of the displayed comparison. If either changes, refresh the comparison before
using the new values. Both Excel downloads use the full-resolution readings.

## Effect of a missing reading

A gap occupying fraction `f` of the window can change the mean by at most `f` times the
descriptor range over that gap, with no finite bound for an unknown range.
For an isolated missing point halfway across a two-hour span in a six-hour window, the omitted trapezoid
weight is one sixth. A complete reading between 576 and 4,608 W/m³ can move
the second example by at most 336 W/m³.
