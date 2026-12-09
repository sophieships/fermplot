# Reactor gas

**Status:** Pure module, 2026-11-27. `services/balance/evaluator/gas.py` builds its arguments
from a closure spec's gas form and the run's channels, and the closure evaluator puts the
totals in the balance record (`scientific-specifications.md`, "Gas form").

`backend/app/services/balance/kernel/gas.py` computes the gas that a vessel exchanges, from one
of three input forms (`services/balance/kernel/gas_record.py`). No value is stored as a derived
channel.

## Net exchange

The result, `GasTotals`, holds the **net exchange** across the vessel as two signed
cumulative series in grams:

- **net oxygen uptake**: oxygen in minus oxygen out;
- **net carbon dioxide release**: carbon dioxide out minus carbon dioxide in.

Net oxygen uptake is the delivered mass of the species `oxygen` in a balance, and net
carbon dioxide release is the removed mass of the species `carbon_dioxide`
(`reactor-balance.md`). Either can fall, for example where more oxygen leaves than
enters. A fall is reported as it is and never clipped. A **step** is the change between
two consecutive knots, and a **span** is a run of consecutive falling steps. The result
lists each span of net oxygen uptake (`oxygen_given_back`) and of net carbon dioxide
release (`carbon_dioxide_taken_up`) with its start, its end and the grams it falls.

The **respiratory quotient** is net carbon dioxide release divided by net oxygen uptake,
in moles, over an interval. `respiratory_quotient` reads both series at the two times
under the gap cap. Net oxygen uptake over the interval at or below zero is
`non_positive_consumption`.

## Inputs

Every field is required and has no default. A field that allows `None` takes it
explicitly. A **fraction** is a mole fraction: a series, or a declared constant.

| Form | Function | Inputs |
| --- | --- | --- |
| `composition` | `gas_totals_from_composition` | one or more inlet lines and the outlet |
| `rates` | `gas_totals_from_rates` | an oxygen uptake rate (OUR) and a carbon dioxide evolution rate (CER) that a controller computed |
| `totals` | `gas_totals_from_totals` | cumulative grams that an instrument reports |

The result names its form. A composition result also names its outlet-flow method, the
inert gas when the method used one, and every inlet line whose flow is a setpoint. A
rates or totals result names none of these.

**Composition.** An **inlet line** is one gas supply into the vessel: air, oxygen
enrichment, carbon dioxide. Air is not assumed. Each line has a name, its molar flow,
whether that flow is `measured` or a `setpoint` (the flow the controller was asked to
deliver, not a meter reading), the basis of its flow and of its fractions, and its oxygen
and carbon dioxide fractions. It can carry the fraction of the outlet's inert gas and a
measured water fraction. The outlet has the basis of its fractions and its oxygen and
carbon dioxide fractions. It can carry a measured outlet flow with its basis, an inert gas
(`nitrogen` or `argon`) with its measured fraction, and a measured water fraction. A
setpoint flow is used.

**Rates.** Each rate comes with its sign and, for a rate per litre, the volume in litres
the controller divided it by, as a series or a declared constant. A rate per litre is in
mol/(L·h); a rate for the whole vessel is in mol/h and has no volume. The module
multiplies a rate back by its volume and sums it. It never recomputes a rate from
fractions, and it never reads the balance's working volume.

**Totals.** Each total comes with its sign and is taken as it is, on its own readings.

A **sign** is `as_named` when a positive value means oxygen taken up or carbon dioxide
released, and `reversed` when it means the opposite.

**Process flow only.** A **process flow** is gas that enters or leaves the vessel. An
inlet line's flow is a process inlet flow, and a measured outlet flow is a process outlet
flow. An **analyser sample flow**, the small stream a gas analyser draws for itself, is
never one of them, and no argument takes one.

**Units.** A flow is in mol/h, a controller total in grams. The module holds no molar
volume and never sees a litre of gas: the reference temperature and absolute pressure of
a gas flow are settled by its unit, before the flow arrives. Molar masses come from
`core/composition.py`.

Response resolution converts cataloged readings to the calculation units before building
the gas record. Fractions are in mol/mol, divisor volumes in liters, flow and whole-vessel
rates in mol/h, volumetric rates in mol/(L·h), and cumulative totals in grams. Percent
readings divide by 100. A gas input needs a compatible catalog unit when the response is
authored. Process flow metrics retain the canonical mol/h and reference-state evidence
requirements in [Scientific unit evidence](scientific-unit-evidence.md#gas-flow-2026-11-27).

The [SI Brochure, Table 7](https://doi.org/10.59161/AUEZ1291) defines milli as 10⁻³.
For example, 50 mmol/(L·h) at a constant 2 L over 10 h releases 1 mol CO₂, or
44.009 g. An OUR of 25 mmol/(L·h) over the same interval takes up 0.5 mol O₂,
or 15.999 g.

## Basis

A fraction on a **dry basis** leaves water out of the gas mixture; on a **wet basis** it
counts the water in. Every flow, and every stream's fractions, declares its basis. There
is no default. A **stream** is one inlet line or the outlet.

A flow multiplies only fractions on its own basis. When a stream's flow and its fractions
are on different bases, the stream's measured water fraction `w` converts the fractions
to the flow's basis:

    y_dry = y_wet / (1 − w)        y_wet = (1 − w) · y_dry

Without a water fraction that stream cannot be used, and the run is `gas_basis_unresolved`.
A water fraction is the measured mole fraction of water in the stream, on the wet basis.
The module never computes one from a vapour pressure or a humidity.

## Outlet flow

The outlet flow `F_out` comes from the first of three methods that the inputs allow:

1. **`measured`**: the measured outlet flow.
2. **`inert_ratio`**: an inert gas, one the culture neither takes up nor gives off,
   measured in the outlet, with its fraction `z` in every inlet line. It passes through
   unchanged:

       F_out = Σ F_j · z_j / z_out

3. **`remainder`**: the gas that is neither oxygen, carbon dioxide nor water passes
   through unchanged:

       F_out = Σ F_j · (1 − yO2_j − yCO2_j − w_j) / (1 − yO2_out − yCO2_out − w_out)

   It is allowed only when each stream's fractions and flow are dry (`w` is 0) or the
   stream carries a measured water fraction.

A derived outlet flow is on the basis of the outlet's fractions. Then, summed over the
inlet lines `j`, with every fraction on its flow's basis:

    net oxygen uptake per hour          = Σ F_j · yO2_j − F_out · yO2_out
    net carbon dioxide release per hour = F_out · yCO2_out − Σ F_j · yCO2_j

Inputs that allow none of the three methods are `gas_basis_unresolved`.

Kilikian and Jurkiewicz use the inert balance to infer outlet flow and take the
ratio of net molar CO₂ release to O₂ uptake (equations 1–3).
[Gas balance technique](https://www.scielo.br/j/bjce/a/hfLW6m7sVJd6xgt4WS794Fh/?lang=en)
The demo corpus declares dry inlet and outlet composition. It uses the remainder
method, keeps the inlet CO₂ term, and reads inlet oxygen from the enriched blend.
For example, FP-510 U03 has outlet O₂ above 30%, paired with a still higher inlet
fraction at the same reading. The volume-normalized rates use the run's measured
working volume. The controller rate columns are reported series.
[Synthetic corpus exports](../synthetic-corpus-sources.md#gas-exports)

## Clocks

A composition or rates result uses the common gas interval, from the latest first reading
to the earliest last reading of the series its form reads. A common interval without
positive duration is `no_shared_interval`. A declared constant sets no bound. Only inputs
the method uses contribute readings: the ledger skips water fractions the method does
not need, and both inlet and outlet inert fractions when outlet flow is measured.
Unavailable readings for those inputs do not refuse the closure. For a closure, the gas
domain is the intersection of the common gas interval and the interval between the first
and last shared liquid assays. An assay endpoint outside that domain is
`no_online_bracket`.

Each series is linear between its readings. For an interval being scored, the rate is
evaluated at its endpoints and the merged gas knots strictly between them, then summed
by the trapezoid rule. Each through-run prefix uses its own right endpoint. An interior
assay can add a sample of the cumulative total without changing the trapezoids used for
any later endpoint or the reported negative spans. The totals form keeps each total on
its own readings.

The [balance clock rules](reactor-balance-clocks.md#reading-times) apply. A repeated time
anywhere in a series read is `repeated_time`. An original segment that overlaps the gas domain
for positive duration and exceeds the caller's `max_bracket_gap_hours` is
`bracket_too_wide` with that segment's bounds. Coverage and divisor volume are checked
on the same domain. The totals form has no gap cap.

The [run gas routes](run-data.md#off-gas-rates) expose the stored declaration
through `GET /api/runs/{run_id}/gas-source`. The series read evaluates the same
composition exchange at each outlet oxygen observation and integrates the rates
on that grid. It keeps refusals at individual knots.

## Oxygen transfer

A workspace scientist declares the inline DO probe's calibration with
`PUT /api/runs/{run_id}/do-calibration` and an `Idempotency-Key`. A viewer reads it
with `GET` on the same route. The declaration records temperature in °C
(`temperature_c`), absolute pressure in atm (`pressure_atm`), and the dry oxygen
fraction (`oxygen_fraction`). Submitting the declaration with the fraction
omitted confirms air (0.2095). The optional `head_pressure_atm` records the
run's absolute head pressure. Otherwise the calculation uses calibration
pressure for the run. The 100% reading corresponds to saturation under the
calibration conditions. A changed declaration advances the data revision and
records the prior and new conditions in the run audit.

Let `T = temperature_c + 273.15` in kelvin and `t = temperature_c` in °C.
For freshwater in equilibrium with moist air at 1 atm, the USGS equation (7)
gives `C₀` in mg/L. The pressure factor uses equations (9)–(11) and absolute
calibration pressure `P_cal` in atm.

```text
C₀ = exp(−139.34411 + 1.575701×10⁵/T − 6.642308×10⁷/T²
         + 1.243800×10¹⁰/T³ − 8.621949×10¹¹/T⁴)                           (7)
F_P = (P_cal − u)(1 − θ P_cal) / [(1 − u)(1 − θ)]                         (9)
θ = 0.000975 − 1.426×10⁻⁵ t + 6.436×10⁻⁸ t²                             (10)
u = exp(11.8571 − 3840.70/T − 216961/T²)                                 (11)
C*cal = C₀ F_P (y_cal / 0.2095) / 31.998                              [mmol/L]
```

Here `y_cal` is the dry oxygen fraction of the calibration gas. The temperature
range is 0–40 °C and both absolute pressures must be within 0.5–2.0 atm, inclusive.
fermPlot applies equation (9) up to 2.0 atm, beyond the memo's fitted range of
0.5–1.1 atm, because its Henry's law pressure factor with a virial correction
applies at bioreactor process pressures.
[USGS Technical Memorandum 2011.03, Attachment A4](https://water.usgs.gov/water-resources/memos/documents/WQ.2011.03.pdf),
[Benson and Krause (1984)](https://doi.org/10.4319/lo.1984.29.3.0620)

The steady-state oxygen balance equates volumetric OUR to
`kLa (C* − C_L)`. Use the existing composition-based OUR in mmol/(L·h), dry
outlet oxygen fraction `y_out`, absolute run head pressure `P`, and calibrated
DO in percent. If the outlet fraction is wet, use the measured outlet water
fraction to convert it to dry. For both gases, multiply the dry oxygen fraction
by the absolute pressure minus the water vapor pressure `u` at the calibration
temperature from equation (11).
[Garcia-Ochoa and Gomez (2009), equations (4)–(5) and (22)–(24)](https://doi.org/10.1016/j.biotechadv.2008.10.006)

```text
d = y_out (P − u) / [y_cal (P_cal − u)] − DO/100
oxygen_transfer_capacity = OUR / d = kLa C*cal                     [mmol/(L·h)]
kla = oxygen_transfer_capacity / C*cal                                    [1/h]
```

Both series have origin `derived` and follow the outlet oxygen grid. The capacity
formula uses the driving fraction directly. The quasi-steady check for both
series uses `C*cal` to convert the change in DO between successive gas knots
to a concentration rate. The first knot, a gas cadence gap, or unavailable or
ambiguous DO across the interval carries `do_interval_unavailable`. A driving
fraction below 0.05 carries `driving_fraction_below_threshold`. An absolute
DO concentration change per hour above 5% of the point's volumetric OUR carries
`do_not_quasi_steady`. Absent calibration carries `do_calibration_missing`.
Calibration conditions or a head pressure outside the model's range carry
`do_calibration_out_of_range`.
Missing dry outlet composition carries `gas_basis_unresolved`. Both derived
series propagate OUR refusals, including `volume_unavailable`, and a
nonpositive OUR carries `non_positive_oxygen_uptake`.

For air calibration at 37 °C and 1 atm, `C*cal` is 6.7270 mg/L or
0.21023 mmol/L. At 1 atm with OUR of 50 mmol/(L·h), outlet oxygen of 19.80%,
and steady DO of 30%, the driving fraction is 0.64511, the capacity is
77.506 mmol/(L·h), and kLa is 368.67 1/h. At 93% DO the driving fraction
is 0.01511 and the point carries `driving_fraction_below_threshold`.

## Refusals

Every refusal is a closed code:

- `gas_basis_unresolved`: a stream whose flow and fractions are on different bases has no
  water fraction, or the inputs allow no outlet-flow method;
- `non_positive_outlet_inert`: the outlet inert fraction, or the outlet remainder, at or
  below zero at a knot, with that time;
- `out_of_range`: an oxygen, carbon dioxide or inert fraction the method uses outside
  `[0, 1]` at a knot, or a line whose fractions of those gases sum to more than 1 at a
  knot. The refusal gives the time and the fraction or inlet line. The ledger checks
  declared constants and interpolated readings together on the line's fraction basis.
  A water fraction the method uses also refuses below 0 or at or above 1, with the time;
- `non_positive_volume`: the volume a rate was divided by, at or below zero at a knot,
  with the channel `volume`, that rate's species and the time;
- `no_shared_interval`, `repeated_time` and `bracket_too_wide`, as in Clocks;
- for `respiratory_quotient`, `no_online_bracket` and `bracket_too_wide` for a time it
  reads, and `non_positive_consumption` with the species `oxygen`.

A refusal names the series as the balance will read the totals. An oxygen fraction,
an oxygen rate or total, and every input both totals read (a flow, a water fraction, an
inert fraction) name the channel `delivered` and the species `oxygen`. A carbon dioxide
fraction, rate or total names `removed` and `carbon_dioxide`.
An inlet sum refusal identifies the line as a whole.

An undeclared basis cannot reach the module: the argument has no default, and a closure
spec whose gas form leaves one undeclared fails validation. A flow without its basis,
an inert fraction without its gas, no inlet line, two inlet lines with one name and a
constant that is not a finite number are the caller's defect.

## Not counted

The totals count only oxygen and carbon dioxide across the gas boundary. Each of these
is not counted and waits in #2517:

- water vapour leaving the vessel;
- volatile products in the off-gas, such as ethanol;
- ammonia stripped by the gas;
- dissolved inorganic carbon and bicarbonate from the medium;
- the delay of the gas line between the vessel and the analyser.
