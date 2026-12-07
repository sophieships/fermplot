# Reactor balance

The evaluator uses this pure module for [balance quantities on several inputs](scientific-specifications.md#balance-quantities-on-several-inputs-2026-11-16).
Run opening declarations have their own API. Balance quantities are available through
the evaluator and the run record builder.

`backend/app/services/reactor_balance.py` computes quantities of an open reactor on
amounts, from one `ReactorRecord` (`services/reactor_record.py`). A fed and sampled vessel
changes volume, so a concentration is not an amount and a ratio of concentration
differences is not a yield.

## Inputs

The species balance follows the unsteady-state material balance in section 6.1 of
[Doran, *Bioprocess Engineering Principles*, 2nd edition](https://www.sciencedirect.com/book/9780122208515/bioprocess-engineering-principles).
Net formation is the change in inventory plus outflow minus inflow. For example,
10 g/L of glucose in 2.000 L at inoculation and 5 g/L in 2.050 L at the end give
inventories of 20.000 and 10.250 g. A feed of 0.050 L at 400 g/L delivers 20.000 g.
With no withdrawals, net formation is 10.250 − 20.000 − 20.000 = −29.750 g.

All series are finite and in canonical units (g, L, h), each on its own clock with times
that never decrease. A record holds:

- the working volume `V(t)`, the volume of broth in the vessel, in a form that declares
  its source;
- analytical sampling, optional, as a cumulative volume `Vs(t)` or a list of
  (time, liters) pairs;
- harvests, as a separate list of (time, liters) pairs for partial and final harvests.
  The first timed final harvest is the latest possible reading in the balance window;
- concentration `c(t)` per species, per litre of broth, or per litre of liquid when the
  species has a liquid fraction `φ(t)`: the litres of liquid in one litre of broth;
- mass delivered `F(t)` per species, optional: a cumulative series, or a list of
  additions, one (time, grams) pair each. A solution channel and stated additions can
  both deliver the same species; their masses add;
- initial charges per species, optional: one (time, grams) pair per charge, such as
  batch medium or inoculum;
- mass removed `R(t)` per species, optional: the cumulative mass that left the vessel
  other than in samples, such as carbon dioxide in the off-gas or ethanol stripped by the
  gas stream;
- a sort for a species with no concentration: `flow_only` or `unassayed`.

Species are the caller's keys. Unit conversion and the choice of which metric is which
species belong to the caller. The pure balance uses concentrations and any liquid
fractions that the caller supplies. In supported methods, the
[v2 evaluator](scientific-specifications.md#biomass-from-optical-density-2026-12-02)
uses a run calibration to convert admitted optical density readings to broth-basis
biomass concentrations before calling the balance.

**Working volume.** The form is the source, and there is no default:

| Form | Source | Series |
| --- | --- | --- |
| `MeasuredVolume` | `measured` | litres from a level or volume probe, which reads `ungassed_volume` or `gassed_level` |
| `WeightOverDensity` | `weight_over_density` | broth mass in grams on a tared scale, over a density |
| `ControllerVolume` | `controller` | litres calculated by the controller |
| `ReconstructedVolume` | `reconstructed` | litres calculated from the additions and withdrawals |

Every result names the source (`volume_source`). The caller supplies the rebuilt
series and any resolved [off-gas totals](reactor-gas.md).
A gassed level is refused, because bubbles raise the level above the broth volume. A
record with no volume is `no_volume_channel`; the module never assumes a constant volume.

**Reconstructed volume.** When the series is declared `not_counted`, working volume at
time `t` is `V(t) − (CO₂ out(t) − O₂ in(t) + evaporation(t)) / ρ(t)` wherever the
inputs cover the reading. The gas terms are signed cumulative net exchange in grams.
Evaporation is cumulative grams from a channel or a constant rate multiplied by hours
since elapsed hour zero. With no evaporation declaration the evaporation term is zero.
The correction tries the declared density, then the run's broth-density channel.

If a required correction input is unavailable at a reading, the balance uses the
supplied volume there and records `rebuilt volume: gas exchange and evaporation not counted`
in `volume_warning`. A `counted` series is used as supplied. `volume_correction`
records the two gas totals, evaporation mass and density used at the balance's end time
when a correction is applied there.

**Density.** For weight over density, `V(t) = M(t) / ρ(t)`. The density is a measured
series, a measured value with the time range it holds for (both ends included), or a
declared constant with a text that says where the number comes from. There is no default
density, and 1.00 g/mL is never assumed.

**Sorts.** A flow-only species (oxygen, carbon dioxide) has no amount in the vessel. An
unassayed species (yeast extract, an ammonium salt nobody measures) was put in, and nobody
measures what is left. A missing concentration is never read as zero.

## Clocks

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

### Rate deliveries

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

### Gas source

Carbon, electron, and mass closures that leave gas unspecified can use the run's
composition and flow declaration. These closures refuse with `run_fact_gas_conflict`
and list the conflicting declaration paths when the run has a gas source and the spec supplies a
gas form, declares a gas absent, or supplies a mass closure's explicit `oxygen_uptake`
or `carbon_dioxide_release` input. Nitrogen closures read no gas. The
[retained input resolver](retained-scientific-inputs.md#balance-input-manifests-2026-12-07)
selects and freezes the gas channels. The existing
[off-gas balance](reactor-gas.md) converts measured percentages to mole fractions
and computes oxygen uptake and carbon dioxide release.

### Counters

`Vs` and every delivered amount are cumulative, so neither may fall inside
the interval the balance reads it over. A reading below the one before it, on any segment
that overlaps that interval, is `decreasing_counter` with the channel and the time of the
reading it falls from; a listed sample or addition below 0 falls at its own time. An
unassayed species' delivered amount is checked from its first reading, because its start
amount reads all of it. The rule is strict: any decrease refuses, however small. The
[balance input builder](run-solutions.md#the-balance-input) converts bottle weights to
delivered amounts and flattens reversals below the stated resolution before the balance
reads the series.

A removed series, and the delivered amount of a flow-only species, are net exchange across
the vessel: out minus in, or in minus out. Either may fall, for example where more oxygen
leaves than enters, and is read as it is, never clipped.

## Quantities

**Amount in vessel.** `n(t) = c(t) · V(t) · φ(t)`, with `φ = 1` for a species read per litre
of broth.

**Shared interval for yields and closures.** One call balances its named species over one interval: from the first
to the last time inside the request at which every named species with a concentration was
observed. Fewer than two shared times is `no_shared_interval`. A flow-only or unassayed
species does not narrow the interval, and the liquid fraction does not either. The result
reports the bounds.

### Opening amount for run formation

Run formation uses the species' opening inventory and closes at the last admitted assay
by the requested end or the first timed final harvest, whichever is earlier. It needs a
unique timed inoculation on the run's elapsed clock. It can close with one assay when
zero was established at inoculation.

- **Measured.** `opening_assay_window:v1` takes the first admitted assay drawn from
  inoculation through 4 h after it, inclusive. It multiplies the concentration by the
  working volume and any liquid fraction at the draw. That draw starts the balance
  interval. Evidence identifies the assay, the elapsed time, its distance from
  inoculation and any zero declaration it overrode.
- **Declared zero.** A declaration supplies zero at inoculation. The result retains the
  declaration with its reason, actor and time. Removing it restores opening resolution
  from the remaining evidence. See [Run data](run-data.md#opening-amount-declarations).
- **Supplied later.** `opening_substrate_supplied_later:v1` supplies zero at inoculation
  for a substrate the catalogue marks as used by cells when the record shows its first
  supply strictly later and there is no opening assay or zero declaration. A positive
  initial charge precludes the rule. A cumulative supply channel must show zero at or
  before inoculation and stay at zero past it before the first increasing segment.
  Evidence cites the rule and the first supply time or the start of that segment.

For a zero opening, the balance uses a zero concentration at inoculation for
withdrawal interpolation. The supplied-later rule also anchors it at zero immediately
before the first supply when that precedes the first assay. Sampling and harvests
follow the same event order and mass accounting as other intervals.

Without a unique inoculation on the run clock, formation refuses
`inoculation_event_missing` with the run, species and recorded inoculation event count.
With an inoculation time, it refuses `opening_amount_missing` with the run and species
when no assay in the window, zero declaration or supplied-later rule establishes the
opening. Later assays can give a closing amount or contribute to withdrawal accounting.

**Net formation over the interval.**

    n(t1) − n(t0) − (F(t1) − F(t0)) + W + (R(t1) − R(t0))

`W` includes analytical samples and harvests. A sampled volume channel contributes
`∫ c φ dVs`. Listed withdrawals contribute `Σ c(τ) φ(τ) v`, each taking the
concentration at its own time. A final harvest at the closing reading follows the
declared order of events. Over a channel, each piece between the merged readings of `Vs`, `c` and `φ` is a quadratic in
time, so Simpson's rule integrates it exactly. Broth removed by sampling is neither
consumed nor formed. Delivered and removed are masses, so the liquid fraction does not
change them. Consumption is negative formation. The result reports `withdrawal_source`:
`channel`, `samples` or `not_supplied`; nothing is refused for `not_supplied`.

A flow-only species has start and end amounts of 0 and withdraws nothing. An unassayed
species starts with its initial charges and the deliveries already included in the
opening state. Its end amount, withdrawn amount and net formation are unknown.

**Yield.** Net formation of one species over net consumption of another, over the two
species' shared interval. Species are never compared over different spans. A species
whose net formation is unknown gives `insufficient_observations`. A scalar yield requires
positive consumption.

### Substrate below the reporting limit

The evaluator can read a left-censored substrate assay. This applies to net formation of
a substrate, the consumption term of a yield, and both specific rates in the consumption
direction. The caller supplies the assay ID, time and reporting limit in g/L. The usual
quality selection and time window apply. A censored assay cannot establish a measured
opening amount. The [retained input resolver](retained-scientific-inputs.md#balance-input-manifests-2026-12-07)
admits reporting limits for the balance's substrate inputs.

The substrate concentration lies between zero and its reporting limit. To find the
endpoints, the evaluator checks how each assay changes the result at zero and at its
limit. For an amount or specific rate, each assay can move the result up or down.
For yield, the evaluator first finds the bounds of consumption and then divides
product formation by that range. If consumption can be zero or negative but can also
be positive, a positive yield has no finite upper bound. If consumption cannot be
positive, the yield gives `non_positive_consumption`.
A specific uptake range keeps a lower end at or below zero when consumption at the
limit is zero or negative.

The outcome is `bounded` with reason `residual_below_quantification_limit`. It carries
the interval endpoints and the assays with their limits. A null endpoint means there is
no finite bound in that direction. The evaluator gives a display value only if both
ends round to the same number at four significant figures. A censored assay with no
effect on the result contributes no evidence to the range. If no censored assay
affects the result, the evaluator gives a scalar. A reporting limit of zero or less
counts as `missing_value`.

Zero residual is an endpoint for the calculation. It cannot serve as the reported
measurement. Substitution can bias later analyses. ICH M10 treats a result below the
lower limit of quantification as unquantified. See [Helsel, *Statistics for Censored
Environmental Data*](https://doi.org/10.1002/9781118162729) and
[ICH M10, *Bioanalytical Method Validation and Study Sample Analysis*](https://ich.org/guidelines/m10/).

Use the full range for limit checks and comparisons. If the range crosses the limit,
the outcome is unknown. A yield from 0.20 to below 0.25 g/g gives an unknown result
against a lower limit of 0.24 g/g. The pilot yield range of 0.223784 to 0.223873 g/g
passes a lower limit of 0.22 g/g. The evaluator does not check limits on these quantities.

**Analytical sample share.** A single analytical draw above 5% of the working volume
just before the draw gives a warning with its time and fraction. A draw of exactly 5% gives no
warning. The balance reads the share when the working volume is available at the draw.
The threshold comes from `sample_share_warning:v1` until conventions v2
carries it. Harvests and cumulative sampling channels do not give individual sample
shares.

**Specific growth rate on amounts.** The slope against time of

    ln n(t) + Σ[-ln(1 − v/Vbefore)] + ∫ dVs / V

Both corrections run from the first fitted observation. For listed samples and harvests,
the declared sample order sets which events to count. `v` is the total volume withdrawn
at one time. `Vbefore` is the working volume just before those withdrawals. With
`reading_after_sample`, add `v` to the working volume read at that time to get `Vbefore`.
If `v` is at least `Vbefore`, the growth fit returns `non_positive_volume`.

Over a sampled-volume channel, the integral uses
the fitted observation times and the merged reading times of the sampled-volume and
working-volume inputs. For weight over density, this includes the scale and any density
series. Reconstructed volume includes the available correction series.
The integral evaluates both volumes at these times and treats them as linear
between those times. The module returns this series.
`growth_rate_on_amounts:v1` fits it with `rate:v1`'s least squares. This is the amount the
culture would hold had nothing been withdrawn. A listed draw leaves the fraction
`1 − v/Vbefore` of the amount. The continuous term follows from
`dn/dt = μ·n − (n/V)·dVs/dt`. Feed dilution does not hide growth and sampling does not
look like death. Adding the withdrawn amount back inside the logarithm is not equivalent,
because withdrawn cells stop growing. The liquid fraction multiplies `n` only: it cancels
in what a sample withdraws over what the vessel holds.

Observations that are not positive are left out, as `rate:v1` does
(`scientific-specifications.md`); fewer than three positive observations is a refusal.
Delivered mass is not subtracted, so a feed that carries the species (cell recycle, a seed
transfer) reads as growth.

### Specific rates

The first and last usable points of each concentration within the requested window bound
its coverage. An evidenced opening can supply the first species point. The calculation
uses the overlap, interpolates concentrations on that span and reads volume, delivered
mass and sampling with the usual balance brackets.

The exposure clock includes the covered window's endpoints and every working-volume and
biomass observation time in it. At each time the biomass amount is the interpolated
concentration multiplied by the working volume read from its declared source. The
cumulative trapezoid sum gives exposure in g biomass·h from the start of the window.
An observation between clock times uses the partial trapezoid of the linearly interpolated
amount. Cumulative species formation counts inventory change minus delivery plus
withdrawals and removals.
The `consumption` direction reverses the sign and refuses non-positive consumption.

`specific_rate:v1` fits cumulative species change against cumulative exposure at the
species observation times. It uses equal-weight least squares with an intercept and
requires at least three species observations. `mean_specific_rate:v1` divides the net
change over the window by exposure at its end. Both return g species/(g biomass·h),
equivalent to 1/h on a common mass basis.
A substrate with too few usable observations gives `insufficient_observations`.

## Refusals

Every way of not answering is a closed code with the channel, species and time that
decided it where known: `no_volume_channel`, `no_online_bracket`, `bracket_too_wide`,
`insufficient_observations`, `no_shared_interval`, `inoculation_event_missing`, `opening_amount_missing`,
`non_positive_consumption`,
`non_positive_amount`, `non_positive_volume`, `repeated_time`, `decreasing_counter`,
`gassed_level`, `no_offline_bracket`, `out_of_range`. `bracket_too_wide` names the bounds
of the segment in place of a time. A repeated time is two readings of one series at one
time, which interpolation cannot choose between. `gassed_level` names the channel
`volume`. `no_offline_bracket` and `out_of_range` name the channel `density` or
`liquid_fraction` with its species; `out_of_range` names the time of the reading that is
out of range, or the time read for a density value or constant.

A non-finite reading, a time out of order, a record with both sampling forms, a liquid
fraction or a sort that contradicts the concentrations, a volume that is not one of the
four forms and a declared density with no source are the caller's defect.

## Scoring

`make analysis-scoring` scores growth on amounts, its interval coverage, biomass net
formation and the biomass and ethanol yields against generator truth. It checks each
yield's electron-balance ceiling (`docs/analysis-scoring.md`). The
first holdout measurements are `docs/evidence/2026-11-15-analysis-scoring-holdout.md` and
`docs/evidence/2026-11-15-biomass-yield-holdout.md`.

## Not covered

An element closure (`closure:v1`, `reactor-closure.md`) covers gas-phase carbon and
oxygen: it counts the net carbon dioxide release and oxygen uptake that its spec's gas
form gives (`reactor-gas.md`; `scientific-specifications.md`, "Gas form"). An ingredient
nobody assays enters it as an unassayed species (`reactor-closure.md`, "Unassayed
ingredients").

Not read by any quantity:

- a feed's composition: the [balance input builder](run-solutions.md#the-balance-input)
  supplies the delivered-mass series for each species;
- the gas terms of `reactor-gas.md`, "Not counted", among them a volatile product
  evaporating with the off-gas;
- carbon monoxide, taken up or released;
- a continuous liquid outflow (`reactor-closure.md`, "Five streams");
- the uncertainty of net formation, yields and closures. The growth rate's interval
  covers only the scatter about its fit.
