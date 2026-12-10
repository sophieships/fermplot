# Run calibrations and scale descriptors

Optical-density biomass calibrations and bioreactor geometric and hydrodynamic scale descriptors.

## Optical density to dry cell weight calibration

A run can declare at most one linear conversion factor per catalog metric of quantity kind `optical_density`:

```text
c_biomass (g DCW / L broth) = OD_canonical × g_per_l_per_unit
```

Rules:

- `g_per_l_per_unit` must be finite and positive; a nonblank `note` (up to 500 characters) must state its experimental origin.
- The factor maps directly to a broth basis; no liquid fraction is applied.
- Published literature ranges (`backend/app/db/seeds/od_dry_weight_factors.csv`, displayed per organism at 600 nm as reference context) never supply an automatic calibration factor.
- Creating, changing, or deleting a calibration increments the run's `data_revision` once. Identical writes are no-ops.
- Fitting a factor from paired observations and correcting nonlinear optical density saturation are outside this specification.

## Bioreactor scale descriptors

A workspace-owned vessel record declares equipment geometry: total volume (L), tank inner diameter `T` (m), impeller diameter `D` (m), impeller type and count, baffle count, sparger type, and ungassed power number `Np` with source reference. It can also store optional equipment limits (airflow, agitation, head pressure). Changing a vessel's geometry increments `data_revision` for every linked run.

Scale descriptors on a run use the latest finite, nonnegative curated reading (default quality selection) from the single eligible acquisition of each required metric; multiple eligible acquisitions or tied latest timestamps render that input unavailable.

- **Working volume `V`:** uses a fixed working volume from the run's gas declaration if present. Otherwise it reads the run's declared working volume at the agitation hour (for `P/V`) or airflow hour (for `vvm`), refusing extrapolation, gassed levels, and uncorrected reconstructed volumes.
- **Gas flow `Q`:** reads `airflow_lpm` expressed at its registered volumetric reference (refused if unregistered). `vvm` uses the reported reference basis. Superficial gas velocity converts `Q` to vessel conditions by `(T_vessel / T_ref) × (P_ref / P_vessel)` using kelvins, interpolated vessel temperature at the airflow hour (`no_temperature_channel` if unbracketed or in a logging gap), and an assumed vessel pressure of `1 atm` (`101,325 Pa`).
- **Fluid property defaults:** power and Reynolds number use water defaults (`ρ = 1,000 kg/m³`, `μ = 0.001 Pa·s`), explicitly labeled as defaults in the returned input evidence.

Let `N = RPM / 60` (s⁻¹).

| Descriptor | Formula | Published basis |
| --- | --- | --- |
| Ungassed power `P` (W) | `Np · ρ · N³ · D⁵` | [Oldshue (1966)][oldshue], [Nienow (2006)][nienow] |
| Power per working volume `P/V` (W/m³) | `P / V` (`V` in m³) | [Oldshue (1966)][oldshue] |
| Impeller tip speed `v_tip` (m/s) | `π · N · D` | [Oldshue (1966)][oldshue] |
| Volumetric gas flow per volume (`vvm`) | `Q / V` (`Q` in L/min, `V` in L) | [Nienow (2006)][nienow] |
| Superficial gas velocity `u_s` (m/s) | `Q_vessel / (π · T² / 4)` (`Q_vessel` in m³/s) | [Garcia-Ochoa and Gomez (2009)][garcia-ochoa-gomez] |
| Impeller Reynolds number `Re` | `ρ · N · D² / μ` | [Oldshue (1966)][oldshue], [Nienow (2006)][nienow] |

*Reference case.* At `37 °C` and `1 atm`, `2 NL/min` (referenced to `0 °C`, `1 atm`) equals `2.2709134 L/min` at vessel conditions. In a tank with `T = 0.13 m` and `V = 2 L`, `u_s = 0.002851495824 m/s` and `vvm = 1`.

Unavailable inputs affect only the descriptors that depend on them, reporting closed codes: `no_vessel`, `no_agitation_channel`, `no_gas_flow_channel`, `no_temperature_channel`, `no_power_number`, `no_working_volume`, or `nonfinite_result`.

[garcia-ochoa-gomez]: https://doi.org/10.1016/j.biotechadv.2008.10.006
[oldshue]: https://doi.org/10.1002/bit.260080103
[nienow]: https://doi.org/10.1007/s10616-006-9005-8
