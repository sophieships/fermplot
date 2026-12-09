# Reactor balance

The evaluator uses this pure module for [balance quantities on several inputs](scientific-specifications.md#balance-quantities-on-several-inputs-2026-11-16).
Run opening declarations have their own API. Balance quantities are available through
the evaluator and the run record builder.

`backend/app/services/balance/kernel/balance.py` computes quantities of an open reactor on
amounts, from one `ReactorRecord` (`services/balance/kernel/record.py`). A fed and sampled vessel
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

[Reactor balance clocks](reactor-balance-clocks.md) describes interpolation, the gap cap
and the order of samples and additions.

### Rate deliveries

[Rate deliveries](reactor-balance-clocks.md#rate-deliveries) use the working-volume
basis declared for each feed rate.

### Gas source

[Gas source clocks](reactor-balance-clocks.md#gas-source) determine which series
the closures read.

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

### Volumetric productivity

Volumetric productivity measures product formation per working volume per time, in
g/(L·h). The volumetric rate convention follows Pauline M. Doran, *Bioprocess
Engineering Principles*, 2nd edition, Academic Press, 2013.

All variants use the [harvest titer](scientific-specifications.md#harvest-titer)
event and prior selection for the closing concentration. The balance still closes at
the event and uses the working volume immediately before the final withdrawal. It
uses the same recorded withdrawal order as the other balances. The final withdrawal
itself contributes no mass to the numerator because the closing amount includes it.

| Variant | Interval | Amount added back | Denominator |
| --- | --- | --- | --- |
| `final_pre_harvest` | Inoculation to final harvest | Earlier partial harvests | Final pre-harvest volume × elapsed hours |
| `culture_average` | Inoculation to final harvest | Analytical samples and earlier partial harvests | Trapezoid integral of working volume over the recorded readings |
| `production_phase` | Selected start event to final harvest | Earlier partial harvests within the interval | Final pre-harvest volume × elapsed hours |
| `whole_cycle` | Inoculation to final harvest | Earlier partial harvests | Final pre-harvest volume × (elapsed hours + declared turnaround hours) |

Each numerator subtracts the starting amount and product delivered from the time of
that amount through harvest. Withdrawal mass is counted over the same span.
A whole-run opening uses an admitted opening assay or a zero declaration with a
reason. An opening assay after inoculation gives the amount at its draw time and
the elapsed time still starts at inoculation. Without either source the balance gives
`opening_amount_missing`. Production phase uses the amount at the selected event.
A supernatant assay uses the run's declared liquid fraction for all concentration-to-amount
conversions. The denominator always uses working volume. A volume step uses the
readings before and after the draw at the times recorded.

Sample share is the total analytical sample volume from inoculation to final harvest
divided by final pre-harvest volume. It uses the same listed withdrawals or
cumulative sample channel as the balance. All variants except whole cycle carry the
label “excludes turnaround.”

A missing harvest event gives `event_missing` on the final harvest role. An event
without a timed, positive final withdrawal volume at that event gives
`final_harvest_withdrawal_missing`. A supernatant assay without a run liquid fraction
gives `liquid_fraction_missing`. Continuous and perfusion operation gives
`productivity_outflow_missing` until the ledger accounts for liquid outflow.

**Reference cases.**

- Batch. Beginning at 1.000 L and zero product, concentration rises at 0.5 g/L/h
  for 20 h. Four 0.050 L samples at 4, 8, 12, and 16 h leave 0.800 L.
  Final pre-harvest productivity is 0.500000 g/(L·h). Culture-average productivity
  is 9.0 g divided by 18.0 L·h, or 0.500000 g/(L·h).
- Fed-batch. Opening product is 0.50 g. Three 0.10 L samples at 10, 20, and 30 h
  have 2, 6, and 10 g/L. A 0.40 L partial harvest at 30 h takes 4.0 g. At 40 h
  the pre-harvest volume is 2.40 L at 14.0 g/L. Readings in (h, L) are
  (0, 2.00), (10, 2.10), (10 + 1/60, 2.00), (20, 2.20), (20 + 1/60, 2.10),
  (30, 2.70), (30 + 1/60, 2.20), and (40, 2.40). Final pre-harvest is
  37.1/96 = 0.386458 g/(L·h). Culture average is 38.9/88.4975 = 0.439560 g/(L·h).
  Sample share is 12.5%. A production phase from 10 h is
  33.4/72 = 0.463889 g/(L·h). A whole cycle with 6 h turnaround is
  37.1/110.4 = 0.336051 g/(L·h).
- Opening amount. At 30 h, harvest is 2.40 L at 12.0 g/L.
  An opening assay of 0.60 g/L at 2.10 L and 0.5 h gives 0.382500 g/(L·h).
  A declared zero in the absence of that assay gives 0.400000 g/(L·h).
  With neither source the result gives `opening_amount_missing`.
  With 0.30 g delivered by the opening assay and 1.30 g delivered by harvest,
  the headline is 26.54/72 = 0.368611 g/(L·h). With recorded volumes of 2.00 L
  at inoculation, 2.10 L at the opening assay, and 2.40 L at harvest, and no
  deliveries or analytical withdrawals, culture average is 0.408605 g/(L·h).
- A perfusion run gives `productivity_outflow_missing`.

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
cumulative trapezoid sum gives exposure in g biomass·h or cells·h from the start of the window.
The biomass input's unit dimension determines the basis. A concentration of the
`viable_cells` species in any cells-per-volume unit supplies the count basis.
Growth on amounts uses that same count times working volume before taking the logarithm.
Both bases require a declared working-volume source.
An observation between clock times uses the partial trapezoid of the linearly interpolated
amount. Cumulative species formation counts inventory change minus delivery plus
withdrawals and removals.
The `consumption` direction reverses the sign and refuses non-positive consumption.

`specific_rate:v1` fits cumulative species change against cumulative exposure at the
species observation times. It uses equal-weight least squares with an intercept and
requires at least three species observations. `mean_specific_rate:v1` divides the net
change over the window by exposure at its end. Both use g species/(g biomass·h) on a
mass basis, equivalent to 1/h. On a count basis they calculate g species/(cell·h) and
report pg/cell/day for a mass-based product or pmol/cell/day for a species with a molar mass.
A substrate with too few usable observations gives `insufficient_observations`.

Over an interval with one doubling, the trapezoid overstates the exact exponential
integral `(X₂ − X₁)Δt / ln(X₂/X₁)` by 4.0%. From 5 × 10⁸ to 1 × 10⁹ cells
over 24 h, the trapezoid gives 1.8000 × 10¹⁰ cells·h and the exponential integral
gives 1.7312 × 10¹⁰ cells·h.

`viable_cell_integrals:v1` returns IVCC in cells·day and IVCD in cells·day/L
between the first and last usable density observations in the window. IVCC uses
the in-vessel exposure above. IVCD integrates the measured concentration without
volume weighting. The scalar value is IVCC. Reported IVCD subtracts the run's imported
cumulative IVCD at the computed window start from its value at the window end. Each
bound uses an exact reading or linear interpolation between its neighboring eligible
readings. The result includes the reading times used and gives the difference in
cells·day/L. If either bound lacks a bracket, reported IVCD is unavailable.

These are amount-balance versions of the published integrated-biomass methods for
specific productivity. The fit follows the per-cell trend-line slope in MacDonald et al. The mean
follows the interval quotient in Metiner et al. Both use net species mass and in-vessel
biomass exposure on the same window.
[MacDonald et al., 2022](https://doi.org/10.1080/19420862.2022.2083465).
[Metiner et al., 2026](https://doi.org/10.1007/s00449-026-03370-2).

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
formation, specific rates and the biomass and ethanol yields against generator truth. It checks each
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
