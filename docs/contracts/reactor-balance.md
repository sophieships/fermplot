# Reactor balance

**Status:** Pure module, 2026-11-16. Its one caller is the evaluator's balance methods
(`services/scientific_balance.py`, `scientific-specifications.md`, "Balance quantities on
several inputs"); no route, job or stored result uses them yet.

`backend/app/services/reactor_balance.py` computes quantities of an open reactor on
amounts. A fed and sampled vessel changes volume, so a concentration is not an amount and
a ratio of concentration differences is not a yield.

## Inputs

All series are finite and in canonical units (g, L, h), each on its own clock with times
that never decrease:

- working volume `V(t)`, measured;
- cumulative broth volume withdrawn by sampling `Vs(t)`, optional;
- concentration `c(t)` per species;
- cumulative mass delivered `F(t)` per species, optional.

Species are the caller's keys. Unit conversion and the choice of which metric is which
species belong to the caller.

Volume is measured, never reconstructed: the volume channel already contains feed, base,
sampling and evaporation. A record without one is refused; the module never assumes a
constant volume.

## Clocks

An observation of a concentration takes `V`, `Vs` and `F` at its own time: the reading at
that time, or linear interpolation between the two online readings around it. A time with
no reading at or before it, or none at or after it, is `no_online_bracket`.

Nothing else is interpolated, except that the two integrals below treat concentration as
linear between observations and both volumes as linear between online readings.

**Gap cap.** A segment is the span between two consecutive readings of one online series.
The cap is the caller's `max_bracket_gap_hours`, which has no default. The cap applies to
every online segment a value or an integral interpolates across, including segments whose
ends are exact readings; a used segment wider than the cap is `bracket_too_wide` with the
channel and the segment's bounds. The segments used are:

- for a value at a time strictly between two readings, the segment around it; a value at
  a reading uses none;
- for `W`, every segment of `Vs` that overlaps the interval;
- for the growth correction, when `Vs` is given, every segment of `V` and `Vs` between the
  first and the last fitted observation.

`F(t1) − F(t0)` interpolates only at its two ends, so the segments of `F` between them are
not capped.

**Counters.** `F` and `Vs` are cumulative, so neither may fall inside the interval the
balance reads it over. A reading below the one before it, on any segment that overlaps
that interval, is `decreasing_counter` with the channel and the time of the reading it
falls from. The rule is strict: any decrease refuses, however small. Noise in a
totaliser or a bottle scale is smoothed before the balance, not inside it.

## Quantities

**Amount in vessel.** `n(t) = c(t) · V(t)`.

**Net formation over an interval.**

    n(t1) − n(t0) − (F(t1) − F(t0)) + W,    W = ∫ c dVs

`W` is the amount withdrawn in samples. Broth removed by sampling is neither consumed nor
formed. Consumption is negative formation. The interval runs from the first to the last
observation of the species inside the request, and the result reports those bounds.

**Yield.** Net formation of one species over net consumption of another, both over one
interval: the first to the last time inside the request at which both were observed.
Species that do not share two observation times are refused, never compared over
different spans. Consumption that is not positive is refused.

**Specific growth rate on amounts.** The slope against time of

    ln n(t) + ∫ dVs / V

with the integral running from the first fitted observation. The module returns this
series; `growth_rate_on_amounts:v1` fits it with `rate:v1`'s least squares. This is the amount the
culture would hold had nothing been withdrawn: from `dn/dt = μ·n − (n/V)·dVs/dt`,
`μ = d/dt [ln n + ∫ dVs/V]`. Feed dilution does not hide growth and sampling does not
look like death. Adding the withdrawn amount back inside the logarithm is not equivalent,
because withdrawn cells stop growing.

Observations that are not positive are left out, as `rate:v1` does
(`scientific-specifications.md`); fewer than three positive observations is a refusal.
Delivered mass is not subtracted, so a feed that carries the species (cell recycle, a seed
transfer) reads as growth.

## Refusals

Every way of not answering is a closed code with the channel, species and time that
decided it where known: `no_volume_channel`, `no_online_bracket`, `bracket_too_wide`,
`insufficient_observations`, `no_shared_interval`, `non_positive_consumption`,
`non_positive_amount`, `non_positive_volume`, `repeated_time`, `decreasing_counter`.
`bracket_too_wide` names the bounds of the segment in place of a time. A repeated time is
two readings of one series at one time, which interpolation cannot choose between. A
non-finite reading or a time out of order is the caller's defect.

## Scoring

`make analysis-scoring` scores growth on amounts and the biomass and ethanol yields against
generator truth and the stoichiometric ceiling (`docs/analysis-scoring.md`); the first
holdout measurements are `docs/evidence/2026-11-15-analysis-scoring-holdout.md` and
`docs/evidence/2026-11-15-biomass-yield-holdout.md`.

## Not covered

Feed composition (only per-species delivered-mass channels are read), evaporation of a
volatile species, gas-phase carbon, biomass from optical density, values censored at a
quantification limit, and uncertainty of net formation and yields. The growth rate's
interval covers only the scatter about its fit.
