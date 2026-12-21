# Off-gas exchange and oxygen transfer

Gas-phase oxygen uptake, carbon dioxide release, respiratory quotient (RQ), and volumetric oxygen transfer (`kLa`) calculations. Derived gas series are computed on demand and are not persisted as raw channels.

## Net exchange and respiratory quotient

Gas exchange produces two signed cumulative series in grams:

- **Net oxygen uptake:** O₂ in minus O₂ out (maps to `delivered` mass of `oxygen` in balances).
- **Net carbon dioxide release:** CO₂ out minus CO₂ in (maps to `removed` mass of `carbon_dioxide` in balances).

Negative steps (net O₂ release or net CO₂ uptake) are preserved without clipping and reported in `oxygen_given_back` and `carbon_dioxide_taken_up` spans.

**Respiratory quotient (`RQ`):** ratio of net molar CO₂ release to net molar O₂ uptake over an interval. Nonpositive net O₂ uptake over the interval returns `non_positive_consumption`. For displayed off-gas RQ series, `off_gas_oxygen_drop:v2` requires the flow-weighted dry inlet O₂ fraction minus the dry outlet O₂ fraction to be at least `0.05` percentage points. The inlet fraction is total inlet O₂ molar flow divided by total dry inlet molar flow. If a wet stream declares no water channel, its exchange rates can still be reported when the flow method permits them, and displayed RQ returns `gas_basis_unresolved`. `off_gas_mass_basis_tolerance:v1` flags a controller-reported RQ within `1%` relative tolerance of the molar RQ scaled by `44.01 / 32.00` (indicating a mass-basis RQ).

## Input forms

Every gas declaration requires explicit inputs with no implicit defaults (air composition is never assumed):

| Form | Required inputs | Notes |
| --- | --- | --- |
| `composition` | One or more inlet lines (flow in `mol/h`, `measured` or `setpoint`, flow/fraction dry or wet basis, O₂ and CO₂ mole fractions, optional inert and water fractions) and outlet composition (fraction basis, O₂ and CO₂ fractions, optional measured outlet flow, inert gas `nitrogen` or `argon`, and water fraction) | Process flows only; analyzer sample draw flows are excluded. |
| `rates` | Controller OUR and CER with sign (`as_named` or `reversed`) and divisor volume (series or constant in `L`) for volumetric rates (`mol/(L·h)`); whole-vessel rates (`mol/h`) omit volume | Multiplied by the declared divisor volume and integrated; never recomputed from fractions or balance working volume. |
| `totals` | Cumulative O₂ uptake and CO₂ release in grams with sign (`as_named` or `reversed`) | Used directly on their own reading times. The first check applies no gap cap, but a closure reads them under its own cap, so sparse totals can still refuse with `bracket_too_wide`. |

Calculation units are `mol/mol` (percent readings divide by `100`), `mol/h`, `mol/(L·h)`, `L`, and `g`. Reference temperature and pressure for molar gas flows are fixed by the metric's registered volumetric reference at unit conversion.

*Unit reference.* Under [SI Brochure, Table 7](https://doi.org/10.59161/AUEZ1291) (`milli = 10⁻³`), `50 mmol/(L·h)` at `2 L` over `10 h` releases `1 mol` (`44.009 g`) CO₂, and `25 mmol/(L·h)` takes up `0.5 mol` (`15.999 g`) O₂.

## Dry and wet basis conversion

A stream's flow must multiply mole fractions on the same basis (`dry` excludes water vapor; `wet` includes it). When a stream's flow basis and fraction basis differ, its measured wet-basis water mole fraction `w` converts between bases:

```text
y_dry = y_wet / (1 − w)          y_wet = (1 − w) · y_dry
```

Water mole fractions are never inferred from vapor pressure or humidity. A basis mismatch without a measured water fraction returns `gas_basis_unresolved`.

Each inlet and outlet composition is checked on its declared fraction basis. The sum of O₂, CO₂, any inert fraction used by the outlet-flow method, and any water measured for wet fractions must be at most 1. Percentage conversion can round a total of 100% to the next binary64 value above 1. The sum check accepts that one-step excess and treats the remainder as zero. Individual fractions must still be in range.

The sum check needs every declared water reading for wet fractions. That series participates in the shared clock even with measured or inert-ratio outlet flow. Missing coverage or excessive gaps therefore limit exchange rates and closures.

## Outlet flow and exchange rates

Outlet molar flow `F_out` is resolved by the first eligible method, following the inert-balance equations (1)–(3) in [Kilikian and Jurkiewicz](https://www.scielo.br/j/bjce/a/hfLW6m7sVJd6xgt4WS794Fh/?lang=en):

1. **`measured`:** measured process outlet flow.
2. **`inert_ratio`:** conserved inert gas (`nitrogen` or `argon`) measured in the outlet and known in every inlet line:

   ```text
   F_out = Σ (F_j · z_j) / z_out
   ```

3. **`remainder`:** conserved non-reactive dry gas (`1 − yO2 − yCO2 − w`), permitted when every stream is dry (`w = 0`) or provides measured `w`:

   ```text
   F_out = Σ [F_j · (1 − yO2_j − yCO2_j − w_j)] / (1 − yO2_out − yCO2_out − w_out)
   ```

With every fraction on its stream's flow basis, instantaneous molar exchange rates (`mol/h`) are:

```text
OUR_vessel = Σ (F_j · yO2_j) − F_out · yO2_out
CER_vessel = F_out · yCO2_out − Σ (F_j · yCO2_j)
```

Inputs supporting none of the three methods return `gas_basis_unresolved`.

## Clocks and integration

Composition and rate forms operate on the common gas interval (latest first reading to earliest last reading across required inputs; nonpositive duration returns `no_shared_interval`). Unused optional series (such as inert fractions when outlet flow is measured) do not restrict coverage or refuse calculations. For closures, the gas domain is the intersection of the common gas interval with the shared liquid assay interval; an assay outside this domain returns `no_online_bracket`.

Series interpolate linearly between readings and integrate by the trapezoid rule over merged gas knots within each scored interval. [Reactor balance clock rules](reactor-balance.md#clocks-event-ordering-and-gap-caps) govern repeated timestamps (`repeated_time`) and `max_bracket_gap_hours` (`bracket_too_wide`). Live run off-gas series evaluate composition exchange at each outlet O₂ knot and retain per-knot refusals.

## Oxygen transfer (`kLa`)

Volumetric oxygen transfer requires a run-scoped DO probe calibration declaring calibration temperature `t` (`0–40 °C`), calibration absolute pressure `P_cal` (`0.5–2.0 atm`), calibration dry O₂ fraction `y_cal` (default air `0.2095`), and optional run absolute head pressure `P` (`0.5–2.0 atm`, defaulting to `P_cal`). Calibration changes increment the run's data revision.

Let `T = t + 273.15` (K). Freshwater air-saturation concentration `C₀` (mg/L) and pressure correction `F_P` follow [USGS Technical Memorandum 2011.03, Attachment A4](https://water.usgs.gov/water-resources/memos/documents/WQ.2011.03.pdf) and [Benson and Krause (1984)](https://doi.org/10.4319/lo.1984.29.3.0620), extended to `2.0 atm` for bioreactor process pressures:

```text
C₀    = exp(−139.34411 + 1.575701×10⁵/T − 6.642308×10⁷/T²
            + 1.243800×10¹⁰/T³ − 8.621949×10¹¹/T⁴)                        (7)
F_P   = (P_cal − u)(1 − θ P_cal) / [(1 − u)(1 − θ)]                       (9)
θ     = 0.000975 − 1.426×10⁻⁵ t + 6.436×10⁻⁸ t²                          (10)
u     = exp(11.8571 − 3840.70/T − 216961/T²)                             (11)
C*cal = C₀ · F_P · (y_cal / 0.2095) / 31.998                       [mmol/L]
```

From the quasi-steady oxygen balance `OUR = kLa (C* − C_L)` in [Garcia-Ochoa and Gomez (2009), equations (4)–(5) and (22)–(24)](https://doi.org/10.1016/j.biotechadv.2008.10.006), using dry outlet O₂ fraction `y_out` and calibrated DO (%):

```text
d                        = y_out (P − u) / [y_cal (P_cal − u)] − DO / 100
oxygen_transfer_capacity = OUR / d = kLa · C*cal              [mmol/(L·h)]
kLa                      = oxygen_transfer_capacity / C*cal          [1/h]
```

Per-knot admissibility checks on the outlet O₂ grid:

- Missing calibration → `do_calibration_missing`; out-of-range temperature or pressure → `do_calibration_out_of_range`.
- Nonpositive OUR → `non_positive_oxygen_uptake`; driving fraction `d < 0.05` → `driving_fraction_below_threshold`.
- Quasi-steady check: `|dC_L/dt| > 0.05 · OUR` → `do_not_quasi_steady`; missing adjacent DO interval or gas gap → `do_interval_unavailable`.

*Reference case.* Air calibration at `37 °C` and `1 atm` gives `C*cal = 6.7270 mg/L = 0.21023 mmol/L`. At `1 atm`, `OUR = 50 mmol/(L·h)`, `y_out = 19.80%`, and steady `DO = 30%`, `d = 0.64511`, transfer capacity is `77.506 mmol/(L·h)`, and `kLa = 368.67 1/h`. At `DO = 93%`, `d = 0.01511` (`driving_fraction_below_threshold`).

## Refusals and exclusions

Closed gas refusal codes: `gas_basis_unresolved`, `non_positive_outlet_inert`, `out_of_range` (gas mole fraction outside `[0, 1]`, inlet or outlet sum `> 1`, or water fraction outside `[0, 1)`), `non_positive_volume`, `no_shared_interval`, `repeated_time`, `bracket_too_wide`, `no_online_bracket`, and `non_positive_consumption`.

Gas balances track O₂ and CO₂ only. Stripped water vapor, volatile products (such as ethanol), stripped ammonia, dissolved bicarbonate/inorganic carbon, and gas-line transport lag are excluded.
