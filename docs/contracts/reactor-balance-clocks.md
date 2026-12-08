# Reactor balance clocks

The [reactor balance](reactor-balance.md) reads each input on its own clock.

## Reading times

An observation of a concentration takes `V`, `Vs`, `F` and `R` at its own time: the
reading at that time, or linear interpolation between the two online readings around it.
A time with no reading at or before it, or none at or after it, is `no_online_bracket`.
For a weight-over-density point lookup, fermPlot reads the scale and the density
independently at the requested time, interpolating each series as needed. It divides the
broth mass by the density at that time.
The reconstructed-volume correction reads each cumulative gas and evaporation
channel on its own clock under the online gap cap. It uses the same offline density
rules as weight over density.

A density series and a liquid fraction are read like a concentration: linear between
their readings, and never capped. A time with no reading at or before it, or none at or
after it, or outside a density value's range, is `no_offline_bracket`. A reading used at
the time that is at or below 0, or a liquid fraction above 1, is `out_of_range`.

By default a reading gives the vessel state just before the samples and additions at
its time. The interval from `t0` to `t1` counts listed events in `[t0, t1)`. An event at
the opening reading changes the state during the interval, and an event at the closing
reading changes the state after it. The source profile for the run's volume readings
can declare `reading_after_sample`, which counts listed events in `(t0, t1]`, or
`reading_before_sample`, which keeps `[t0, t1)`. A cumulative channel is read at the
same instant as the vessel state at each bound. A list uses its event times directly,
with no interpolation or gap cap.

When the volume readings lack a common declaration, `sample_order_default:v1` assumes
`reading_before_sample`. The reactor record carries one `sample_order_assumption` for
the run when a sample time coincides with a volume reading. It gives the rule version
and the count of distinct coinciding times.

For readings of 2.000, 1.900 and 1.800 L and product concentrations of 1.0, 3.0 and
5.0 g/L at 0, 10 and 20 h, three 0.100 L draws give 7.400 g of net formation with
`reading_before_sample` (9.0 − 2.0 + 0.4). With `reading_after_sample` the same readings
give 7.800 g (9.0 − 2.0 + 0.8). This applies the unsteady-state material balance
described in [Doran, section 6.1](https://www.sciencedirect.com/book/9780122208515/bioprocess-engineering-principles)
with fermPlot's event ordering. Preparation retains the chosen order and its profile
evidence. The balance result carries the default-rule note when it applies.

Initial charges belong to the opening state regardless of their recorded times or
the window bounds. They are excluded from delivered mass. The measured opening amount
already includes them. For an unassayed species the balance sums their mass into its
opening amount.

**Gap cap.** A segment is the span between two consecutive readings of one online series.
The cap is the caller's `max_bracket_gap_hours`, which has no default. The cap applies to
every online segment a value or an integral interpolates across, including segments whose
ends are exact readings; a used segment wider than the cap is `bracket_too_wide` with the
channel and the segment's bounds. The segments used are:

- for a value at a time strictly between two readings, the segment around it; a value at
  a reading uses none;
- for `W` over a channel, every segment of `Vs` that overlaps the interval;
- for the growth correction over a channel, every segment of `V` and `Vs` between the
  first and the last fitted observation; over a list, the segment of `V` around each
  sample.

`F(t1) − F(t0)` and `R(t1) − R(t0)` interpolate only at their two ends, so the segments
between them are not capped.

## Rate deliveries

The run reader scales each feed rate before applying the trapezoid rule on its
reading times. A `vessel` rate uses its logged whole-vessel value. A `current_volume`
rate is multiplied by the working volume at each rate reading. An `initial_volume`
rate is multiplied by the working volume at the run's unique inoculation event.
Each volume lookup uses the run's declared source and the balance gap cap.
The gap cap also applies to the rate segments used by the integral.

The cumulative delivery starts at zero at the first rate reading. The solution's
strength converts that delivery to cumulative grams of each species. The balance
adds those grams to the species' other deliveries and reports the solution name,
the rate basis, and the liters used for an initial-volume basis. A failed volume
lookup gives the existing volume refusal with the solution's name. An initial-volume
rate without a unique inoculation on the run clock gives `inoculation_event_missing`
with the solution's name and the recorded inoculation event count.

Run solution deliveries are attached to the species the spec names through their metrics.
The result accounts for delivered species outside those roles without reading their delivery
channels. An explicit delivered role and a run solution delivering its species refuse with
`delivered_twice`, naming the role and the relevant `solutions.<name>` sources.
Solution-building refusals and `bottle_reversal` also name `solutions.<name>`.

## Gas source

Carbon, electron, and mass closures that leave gas unspecified can use the run's
composition and flow declaration. These closures refuse with `run_fact_gas_conflict`
and list the conflicting declaration paths when the run has a gas source and the spec supplies a
gas form, declares a gas absent, or supplies a mass closure's explicit `oxygen_uptake`
or `carbon_dioxide_release` input. Nitrogen closures read no gas. The
[retained input resolver](retained-scientific-inputs.md#balance-input-manifests-2026-12-07)
selects and freezes the gas channels. The existing
[off-gas balance](reactor-gas.md) converts measured percentages to mole fractions
and computes oxygen uptake and carbon dioxide release.

The generated corpus declares its process source's elapsed zero as the run's zero.
This lets a closure join the process readings to the run's assay clock.
