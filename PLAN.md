# fermPlot v0.2 — Comparison & Quality

Drafted 2026-05-15. Follows the v0.1 coordination pattern from #286.

## Status

Completed via coordination issue #336 and follow-up hardening through PRs #337,
#344, #345, and this cleanup branch. This document is retained as historical
context for the v0.2 queue, not as an active execution plan.

Closed or addressed scope includes configurable quality rules, derived metric
materialization, comparison grid/overlay views, grid synchronization, and
synthetic fixture hardening. Follow-up issues that may still exist or be filed
for future milestones include independent fixture audits, quality-rule policy
tuning, derived-metric transaction ergonomics, comparison-grid polish, and
campaign/lab-operations workflows.

## Milestone purpose

`v0.2-comparison-quality` builds on the v0.1 data-trust foundation. Three goals:

1. **Quality you can trust** — extend ingestion-time validation beyond range checks to spikes, flatlines, warm-up windows, and impossible values, with per-metric configurable rules.
2. **Persisted analytics** — store derived metric results (yields, productivities, μ_max, etc.) as versioned, lineage-aware artifacts reusing the `AnalysisRun` / `AnalysisResult` pattern from #294.
3. **Comparison UI completion** — small-multiples grid view, view-mode toggle, and synchronized interactions on top of the already-shipped `POST /runs/compare` backend.

Curated `Measurement` remains the public read surface. Corrections still route through `CorrectionService`/`CurationAction`. Metric identity is still `MeasurementType` id+code. Sparse contracts are preserved.

## Discovery findings (relevant to scoping)

Verified against current `main` on 2026-05-15.

- **#175 bulk data endpoint** — substantively shipped. `POST /runs/compare` in `backend/app/api/endpoints/runs.py:269` reads curated `Measurement`, accepts `run_ids`, `metrics`, `quality`, `event_anchor`, `phase_filter`, `max_points_per_series`, and is unit-aware via `requested_unit` + `compatibility_mode`. The realized contract matches #175's intent. **Close as substantively shipped.**
- **#176 alignment anchors** — substantively shipped. `RunComparisonAlignmentMode = Literal["relative", "absolute"]` combined with the optional `event_anchor: Optional[str]` reaches all three modes from the issue body (run-start = `relative`+no-anchor, event-anchor = `relative`+anchor, absolute = `absolute`). **Close as substantively shipped.** Frontend exposure of these modes folds into #179.
- **#171 quality rules** — only range checks exist in `backend/app/services/ingestion_pipeline.py:555 _step_validate` (`below_range`, `above_range`). No spike/flatline/warm-up logic. The `ValidationFlag` shape and `build_validation_flag` helper in `backend/app/core/quality.py` are already standardized — extend, don't redefine.
- **#178/#179 comparison UI** — `ComparisonView` exists at `frontend/src/features/comparison/comparison-view.tsx` as a single echarts overlay. No grid view, no view-mode toggle. Real frontend work.
- **#177 derived metrics** — no persistence today; `BioprocessCalculator` runs on demand. The analytics persistence pattern is established by `AnalysisRun` / `AnalysisResult` (#294, PR #311). Reuse it.

## Execution Order (authoritative)

Implement issues serially in this exact order. Each step is one branch (`goal/<issue-number>-<short-slug>`) and one PR. Do not select issues by label-scan; the order is fixed.

### Step 0 — Housekeeping (no PR)

- Close **#175** with: *"Substantively shipped via PR #326. `POST /runs/compare` is the realized contract — curated `Measurement`, multi-run, deterministic ordering, explicit truncation, missing-run/metric reporting, unit-aware. If a non-comparison generic bulk endpoint is needed later, file a fresh issue with the use case."*
- Close **#176** with: *"Substantively shipped via PR #326. All three alignment modes are reachable through `RunComparisonAlignmentMode` + `event_anchor`. Frontend exposure of mode selection is tracked in #179."*
- Open coordination issue `[coordination] v0.2 — comparison & quality` (template at the bottom of this doc).
- Create milestone `v0.2-comparison-quality` and assign #171, #177, #178, #179 to it.

### Step 1 — #171 Data quality rules engine

**Branch:** `goal/171-quality-rules-engine`

**Backend module:** new `backend/app/services/quality_rules/` package.

```
quality_rules/
  __init__.py          # public exports
  base.py              # Rule protocol, RuleContext, RuleResult
  engine.py            # RuleEngine: load rules from MeasurementType, dispatch per group
  rules/
    __init__.py
    range_rule.py      # extracted from current _step_validate
    spike_rule.py
    flatline_rule.py
    warmup_rule.py
    impossible_rule.py
  registry.py          # name -> Rule class lookup
```

**Rule protocol** (sketch):

```python
class Rule(Protocol):
    code: str  # "spike", "flatline", "warmup", "impossible", "range"

    def evaluate(
        self,
        rows: list[MeasurementNormalized],   # already grouped by metric for this run
        metric_type: MeasurementType,
        params: Mapping[str, Any],
    ) -> list[tuple[MeasurementNormalized, ValidationFlag]]: ...
```

**Schema change (one migration):**

- Add `MeasurementType.quality_rules JSONB NOT NULL DEFAULT '[]'::jsonb`.
- Each entry: `{"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0}, "severity": "warn"}`.
- No data backfill required — empty array == range-only behavior, identical to today.

**Rules to ship (parameter defaults are starting points; admin-tuneable):**

| Rule | Params | Default | Semantics |
|------|--------|---------|-----------|
| `range` | none (uses `MeasurementType.valid_range_min/max`) | — | unchanged from today |
| `spike` | `window: int`, `threshold_sigma: float` | 5, 4.0 | flag points where \|x − rolling_mean\| > σ · rolling_stddev over the prior `window` samples |
| `flatline` | `min_consecutive: int`, `epsilon: float` | 10, 0.01 | flag runs of N+ consecutive samples within ε of each other |
| `warmup` | `duration_hours: float` | 0.25 | flag points within the first T hours after run_start_ts_utc |
| `impossible` | `hard_min: float`, `hard_max: float` | per-rule config | flag points outside hard physical bounds (e.g., pH < 0, % > 100) |

**Pipeline integration:** Refactor `_step_validate` (lines 555–619) to:

1. Group `norm_rows` by `(run_id, measurement_type_id)`.
2. Sort each group by `time_hours` (existing).
3. Load `MeasurementType.quality_rules` once per type; default to `[{"rule":"range"}]` if empty (back-compat).
4. Dispatch `RuleEngine.evaluate(group, metric_type, rules)` and merge resulting flags into `norm.validation_flags`.
5. Bump `norm.quality = "suspect"` whenever any flag with `severity in {"warn","error"}` is added.

**API surface:**

- `GET /metric-types/{id}/quality-rules` → list rule configs.
- `PUT /metric-types/{id}/quality-rules` → replace rule configs (validated against `registry` of known rule codes).
- No RBAC gating in v0.2 — uses the existing `require_auth` dependency. RBAC tightening tracked in #186.
- All writes audit-logged through `AuditContext` / `log_event` (`target_type="metric_quality_rules"`).

**Acceptance criteria:**

- New `validation_flags` rules dispatch through `MeasurementType.quality_rules`.
- Per-metric configurability via the new API; per-rule params persist correctly.
- Existing range-check behavior unchanged when `quality_rules == []`.
- Unit tests per rule (parametric: clean input → no flag; pathology input → exactly the expected flags).
- One integration test that runs a full ingestion job against a pathology CSV and asserts the persisted `validation_flags`.

**Risks / decisions:**

- **Memory** — windowed rules need each group in memory. Existing pipeline already calls `.all()` on normalized rows, so no regression.
- **Rule ordering** — rules are independent; `validation_flags` is a list, not a set. If the same point is flagged by multiple rules, all flags are recorded.
- **Warmup needs `run_start_ts_utc`** — older runs without it skip the warmup rule (emit one info-level pipeline log, not a per-point flag).

### Step 2 — #177 Derived metrics storage

**Branch:** `goal/177-derived-metrics`

**New model** (additive migration):

```python
class DerivedMetric(Base):
    __tablename__ = "derived_metrics"

    id = Column(UUID, primary_key=True, server_default=text("uuid_generate_v4()"))
    run_id = Column(UUID, ForeignKey("runs.id"), nullable=False, index=True)
    measurement_type_id = Column(UUID, ForeignKey("measurement_types.id"), nullable=False)
    method = Column(String(64), nullable=False)         # e.g., "yield_xs", "mu_max", "productivity"
    version = Column(Integer, nullable=False, default=1)  # increments per recompute
    value_numeric = Column(Numeric, nullable=True)
    value_text = Column(String, nullable=True)
    unit_id = Column(UUID, ForeignKey("units.id"), nullable=True)
    analysis_run_id = Column(UUID, ForeignKey("analysis_runs.id"), nullable=False)
    lineage_hash = Column(String(64), nullable=False)   # sha256 of upstream measurement ids
    computed_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("run_id", "measurement_type_id", "method", "version"),
        Index("idx_derived_metrics_run_method", "run_id", "method"),
    )
```

**`lineage_hash` computation:**

```python
def compute_lineage_hash(measurement_ids: Iterable[UUID]) -> str:
    sorted_ids = sorted(str(m) for m in measurement_ids)
    return hashlib.sha256("|".join(sorted_ids).encode()).hexdigest()
```

Note: hash inputs are the **curated** measurement ids that fed the calculation, not the raw rows. This makes the hash invariant under reprocessing that produces equivalent curated rows, and changes when a correction lands.

**Service module:** `backend/app/services/derived_metrics.py`.

- `compute_for_run(db, run_id) -> list[DerivedMetric]` — invokes `BioprocessCalculator` exactly as the on-demand analysis endpoint does, then maps `AnalysisResult` payloads into `DerivedMetric` rows tied to a fresh `AnalysisRun`.
- `read_latest(db, run_id) -> list[DerivedMetricRead]` — returns the highest-version row per `(measurement_type_id, method)` with a `stale: bool` computed by re-hashing current curated measurements and comparing to stored `lineage_hash`.

**API:**

- `GET /runs/{run_id}/derived-metrics` → list latest, each with `stale: bool`.
- `POST /runs/{run_id}/derived-metrics/recompute` → enqueue/run a fresh `AnalysisRun`, persist new `DerivedMetric` rows with incremented `version`.
- Both audit-logged.
- No public write endpoint — derived metrics are computed, never user-supplied. Corrections still flow through `CorrectionService` and trigger staleness on next read.

**What we do not do in v0.2:**

- No automatic recompute on reprocess/remap. Staleness is surfaced; the user (or a future worker) drives recompute. This keeps the cost model explicit.
- No comparison-endpoint integration. Comparison still reads curated `Measurement`, not derived metrics.

**Acceptance criteria:**

- Derived metrics are versioned (no overwrite).
- `stale: true` correctly surfaces after a curated-measurement correction lands.
- Recompute endpoint produces a new version, audit-logged, idempotent within a single request.
- Test that reuses `BioprocessCalculator` instead of duplicating yield/productivity logic.

### Step 3 — #178 Small multiples grid view

**Branch:** `goal/178-small-multiples-grid`

**Frontend module:** `frontend/src/features/comparison/`

```
comparison/
  comparison-view.tsx           # existing — adds view-mode rendering switch (toggle lands in #179)
  views/
    overlay-chart.tsx           # extracted from existing comparison-view chart code
    small-multiples-grid.tsx    # new
  hooks/
    use-comparison-params.ts    # extend with viewMode
    use-shared-axis-extents.ts  # new: compute shared y-axis ranges across panels
  lib/
    build-chart-option.ts       # extracted from comparison-view.tsx; shared by both views
```

**Implementation notes:**

- One echarts instance per run × metric panel, rendered into a CSS grid (`grid-template-columns: repeat(auto-fit, minmax(280px, 1fr))`).
- Virtualize with `@tanstack/react-virtual` (already a dep in this project; if not, add it before the grid lands). Render row-of-panels chunks (3–4 per row) and mount/unmount on scroll. Target 25 runs without jank.
- **Shared y-axis scale per metric** computed once across all visible runs and passed to every panel — without this, "visual comparison" is invalid. Compute in `use-shared-axis-extents`.
- Reuse `buildChartOption` from the extracted lib module — do not duplicate echarts config.
- Toggle UI is part of #179; this step ships the grid component plus a temporary `?view=grid` URL flag so manual testing can reach it.

**Acceptance criteria** (matches #178 body):

- Grid renders individual charts per selected run, one panel per (run × metric) or one panel per run with overlaid metrics — decide based on metric count: ≤2 metrics → one panel per run with overlay; ≥3 → one panel per (run, metric) pair.
- Shared y-axis scale per metric across panels.
- Metric selector controls displayed metrics (reuses existing comparison-view metric chooser).
- Virtualization handles 25 runs at 60 fps in Chromium dev tools.
- Responsive: 1 / 2 / 3 / 4 columns at standard breakpoints.

**Tests:**

- Vitest for `use-shared-axis-extents` (clean math).
- Vitest snapshot for `small-multiples-grid` rendering with mock data.
- Manual browser pass (start `bun dev`, exercise with synthetic 25-run campaign — see "Synthetic data" section).

### Step 4 — #179 Overlay chart + view-mode toggle

**Branch:** `goal/179-overlay-and-toggle`

**Implementation notes:**

- Add a `ViewModeToggle` to `ComparisonView`'s toolbar: `overlay | grid`. URL-state via `useComparisonParams` so the choice survives reload and is shareable.
- In grid mode, wire `echarts.connect(<group-id>)` across all rendered instances for synchronized zoom, pan, and tooltip crosshair. Disconnect on view-mode switch.
- Refactor `comparison-view.tsx` so the chart body is one of `<OverlayChart />` or `<SmallMultiplesGrid />`; toolbar + run/metric selection live in the parent.
- Expose the existing alignment + event-anchor + phase-filter controls in the toolbar (today they're partially scaffolded but not all rendered). This is the place to surface what #176 already supports server-side.

**Acceptance criteria** (matches #179 body):

- Toggle switches between overlay and grid without remounting selection state.
- Synchronized zoom/pan/hover across grid panels via `echarts.connect`.
- Mode persists in URL.
- All existing comparison-view tests pass; add vitest for toggle behavior and one for synchronized hover.

### Step 5 — Coordination close-out (no PR)

- Update the v0.2 coordination issue status block to "complete" after #179 merges.
- Close the coordination issue.
- Close the milestone.
- Move #181 (re-scoped), #182, #183, #184, #185 into a new v0.3 milestone if you want to plan that next.

## Operating rules for goal agents

Same as v0.1 (verbatim where applicable):

- Start every PR from clean, updated `main`.
- Read the **body** of the current issue. Body is the only source of truth.
- Locked contracts (`docs/contracts/*.md`) are immutable unless an issue explicitly changes them.
- `MeasurementRaw` is immutable. Corrections never mutate it.
- Every measurement correction routes through `CorrectionService`/`CurationAction`.
- No `fastapi.Request` parameter inside `backend/app/services/*`. Take `AuditContext`.
- No `dict[str, Any]` for audit payloads. Use the typed snapshot module.
- No `raise ValueError(...)` to signal HTTP status. Use the `CurationError` hierarchy.
- No unbounded `.all()` queries on `measurement_raw` or `measurement`. Aggregate in SQL.
- One snapshot helper per shape. Do not duplicate snapshot builders.
- Every PR must include verification output and run the Opus PR review loop.
- After each merge, update the "Status" section of the v0.2 coordination issue.

## Stop conditions

- A migration could destroy non-regenerable data.
- A locked-contract conflict appears.
- Credentials or secrets are needed.
- Local verification repeatedly fails after documented attempts.
- Security or RBAC scope appears beyond the issue body. Punt to #186.
- Two issues require an architectural decision not already made in this plan.

## Verification recipe per PR

```bash
# Backend
cd backend
uv run alembic upgrade head
uv run pytest -x
uv run ruff check .

# Frontend (steps 3, 4 only)
cd frontend
bun run typecheck
bun run lint
bun run check
bun run test
bun run build
```

For step 3/4: also start `bun dev`, log into a dev environment seeded with the synthetic comparison campaign (see below), and exercise both view modes end-to-end with 25 runs.

## PR body template

```
## Summary
- What changed
- Closes #N

## Contract compliance
- Public read surface:
- Metric identity:
- Curation/correction:
- Migration/data preservation:
- Sparse time-series contract:
- AuditContext usage (no Request in services):
- Typed audit snapshots (no dict[str, Any]):

## Verification
Commands run and their output.

## Migration notes

## Screenshots or API examples (if applicable)

## Follow-up issues

## Opus review loop
- Pass 1: <state> → <commit SHA if fixed>
- Pass 2: <state> → <commit SHA if fixed>
- Final: <state>
```

---

# Synthetic data for v0.2 testing

Existing `backend/sample-data/synthetic_data_0[1-6].csv` files visually resemble a fermentation but lack the **cross-metric coherence** needed to exercise:

- Quality rules that depend on physically plausible neighbor metrics (a spike in DO that doesn't track agitation is a sensor fault; a spike that does is a control transient).
- Derived-metric calculations whose ground truth we can assert against.
- Comparison views that need many runs with controlled variability.

A bioprocess engineer would not trust the current data to expose subtle bugs because it doesn't satisfy mass balances. We need a first-principles simulator.

## Design goals

1. **Mass-balance-correct** — carbon balance closure ≤ 2%, gas balance closure ≤ 5%, water/volume balance exact.
2. **Cross-metric coherent** — biomass, substrate, off-gas, DO, base feed, and product all consistent with each other under the same parameter set.
3. **Run-to-run variable** — parameter distributions reflect real biology (μ_max ~ N, lag phase ~ LogNormal, induction timing ~ N).
4. **Ground truth available** — the simulator emits both the noisy "observed" CSV and a clean "truth" JSON next to it, so derived-metric tests can assert within a tolerance.
5. **Built-in pathologies** — sensor faults are injectable so quality-rule tests have unambiguous expectations.

## First-principles model

### Microbial fed-batch (E. coli on glucose — primary recipe)

**Monod growth:**

$$\mu = \mu_{max} \cdot \frac{S}{K_S + S}$$

- μ_max: 0.6–0.9 1/h (aerobic glucose), reduced to 0.3 during induction
- K_S: ~0.05 g/L

**Biomass dynamics:**

$$\frac{dX}{dt} = \mu \cdot X - k_d \cdot X - \frac{F}{V} \cdot X$$

- X: g DCW / L, OD600 ≈ 0.4 · X (strain-dependent; emit both)
- k_d: 0 during growth; 0.01–0.05 during stationary phase
- F/V: dilution from fed-batch addition

**Substrate (glucose) — Pirt equation:**

$$\frac{dS}{dt} = -\frac{1}{Y_{XS}} \cdot \mu \cdot X - m_S \cdot X + \frac{F_S \cdot S_{in}}{V} - \frac{F}{V} \cdot S$$

- Y_XS: 0.45–0.55 g DCW / g glucose (aerobic), drops to ~0.15 with overflow
- m_S: 0.025 g / g / h
- S_in: 500 g/L feed concentrate (typical), F_S ramped at 8h

**Product (Luedeking-Piret, mixed-association):**

$$\frac{dP}{dt} = \alpha \cdot \mu \cdot X + \beta \cdot X$$

- α: 0.1–0.3 g product / g DCW (growth-associated component)
- β: 0.01–0.05 g / g / h (non-growth-associated; dominates after induction)

**Off-gas (mass balance, the part most generators get wrong):**

$$\text{OUR} = q_{O2} \cdot X = \frac{F_{air}}{V} \cdot 60 \cdot \frac{1}{V_{mol}} \cdot (y_{O2,in} - y_{O2,out})$$

$$\text{CER} = q_{CO2} \cdot X = \frac{F_{air}}{V} \cdot 60 \cdot \frac{1}{V_{mol}} \cdot (y_{CO2,out} - y_{CO2,in})$$

where V_mol ≈ 22.4 L/mol at STP, F_air in L/min, V in L. Solve for y_O2,out and y_CO2,out from the OUR/CER that the biology produces — this guarantees the off-gas readings are consistent with metabolism.

- q_O2: 8–14 mmol O2 / g DCW / h during exponential, drops to 2–4 in stationary
- RQ = CER / OUR: 1.0 ± 0.05 under pure respiration, > 1 under overflow (acetate/ethanol), < 1 during lipid biosynthesis
- y_O2,in = 0.2095, y_CO2,in = 0.0004 (atmospheric air)

**Dissolved oxygen (control-loop coupled):**

$$\frac{dC_{O2}}{dt} = k_L a \cdot (C^* - C_{O2}) - q_{O2} \cdot X$$

- C*: 0.21 mM at 37 °C, 1 atm air; scale to % saturation for emission (0–100% nominal)
- k_L a: scales with agitation^a · F_air^b. Use k_L a = c · (RPM/300)^2.1 · (F_air/V)^0.5 with c tuned so DO can stay above setpoint at peak demand
- Closed-loop agitation cascade: when DO < setpoint (typical 30%), ramp RPM 300 → 1200 with PID dynamics

**pH and base addition:**

- Acid production rate from overflow: 5–10 mmol H+ / g DCW
- Base (NaOH or NH4OH) is added to maintain pH 7.0 ± 0.05; integrate base mass to emit `Base Weight (kg)`
- pH spikes briefly with each base bolus (~+0.03) — useful for spike-rule tests

**Temperature:**

- Setpoint 37 °C ± 0.1 (E. coli), 30 °C ± 0.1 (yeast)
- Heat of metabolism creates a +0.05–0.1 °C steady-state offset during peak respiration

### Mammalian cell culture (CHO fed-batch — secondary recipe)

Different regime, different ranges:

- VCD: starts 5×10⁵ cells/mL, peaks 1.5×10⁷
- μ_max: 0.03 1/h (doubling ≈ 23 h)
- Glucose: 6 → 0 g/L, feed maintains > 1 g/L
- Glutamine: 4 → 0 mM (consumed faster than glucose on a molar basis)
- Lactate: accumulates 0 → 3 g/L (then re-consumed in late phase)
- Ammonia: 0 → 5 mM (inhibitory > 3 mM)
- Viability: 99% → 70% over 12-day campaign
- pH 7.0 ± 0.05, T 36.5 ± 0.1 °C
- No off-gas required (low OUR)

### Yeast aerobic (S. cerevisiae — tertiary recipe)

- μ_max: 0.4 1/h aerobic, crashes to ~0.1 under Crabtree effect
- Ethanol byproduct appears when glucose > 0.5 g/L (Crabtree) — RQ rises above 1.2

## Generator architecture

```
backend/scripts/synth_data/
  __init__.py
  models.py            # Pydantic: RunRecipe, OrganismParams, Pathology, CampaignRecipe
  organisms/
    __init__.py
    ecoli_glucose.py   # parameters + ODE definition
    cho_fedbatch.py
    yeast_aerobic.py
  kinetics.py          # ODE primitives: monod, pirt, gas_balance, do_balance, ph_balance
  sensors.py           # Noise / drift / pathology injectors
  pathologies.py       # SpikeFault, FlatlineFault, WarmupArtifact, RangeExcursion, Dropout
  simulator.py         # ODE integration (scipy.integrate.solve_ivp), event detection, sampling
  csv_writer.py        # fermPlot multi-frequency CSV emitter, matches existing file shape
  truth_writer.py      # ground-truth JSON sidecar (parameters, derived metrics)
  campaigns/
    ecoli_glucose_baseline.toml
    cho_fedbatch_baseline.toml
    yeast_aerobic_baseline.toml
    quality_rule_test_suite.toml
    comparison_25run_screen.toml
  generate.py          # CLI entrypoint
  tests/
    test_mass_balance.py
    test_gas_balance.py
    test_derived_yields.py
```

### CLI

```bash
# Generate a single run from a recipe
uv run python -m backend.scripts.synth_data.generate \
    --recipe ecoli_glucose_baseline \
    --seed 42 \
    --out backend/sample-data/v2/

# Generate a campaign
uv run python -m backend.scripts.synth_data.generate \
    --campaign comparison_25run_screen \
    --out backend/sample-data/v2/comparison_screen/

# Generate the quality-rule test suite (deterministic, fixed seeds)
uv run python -m backend.scripts.synth_data.generate \
    --campaign quality_rule_test_suite \
    --out backend/sample-data/v2/qa/
```

Each generated artifact is a pair:

- `run_<seed>_<recipe>.csv` — observed (noisy, sampled, possibly pathological)
- `run_<seed>_<recipe>.truth.json` — clean ground truth (input parameters + computed truth metrics: μ_max, Y_XS, productivity, peak OUR/CER, etc.)

### Pathology library

Each pathology is a deterministic transform applied after the clean ODE solve. The recipe declares which to apply, with parameters. Pathologies for `quality_rule_test_suite.toml`:

| Recipe key | Pathology | Expected flags |
|------------|-----------|----------------|
| `clean` | none | none |
| `do_probe_spike` | one +30% DO spike at 12.5 h, duration 30 s | one `spike` flag on DO at t≈12.5 |
| `ph_probe_flatline` | pH stuck at 7.02 from 24 h to 48 h | one `flatline` flag spanning the window |
| `temp_warmup` | T = 20 °C ramping to 37 °C over first 15 min | warmup flags on temperature during ramp |
| `negative_glucose` | one glucose reading of −0.5 g/L | one `impossible` flag |
| `range_excursion` | temperature climbs to 42 °C from 30–35 h | range flag on each affected sample |
| `dropout` | gap in DO data from 18–20 h | no flag — gap, not a value (separate test) |

The integration test asserts: for each pathology recipe, after ingestion the persisted `validation_flags` exactly match the expected set (allowing for additive flags from the always-on `range` rule).

### Campaign recipes for comparison testing

`comparison_25run_screen.toml`:

- 25 runs of `ecoli_glucose_baseline` with varied feed start time (6–10 h) and induction strength (0.5 mM → 1.0 mM IPTG-equivalent).
- 3 runs intentionally fail (low product) to give the comparison UI meaningful contrast.
- Expected yields and titers cluster around the parameter sweep — useful for the small-multiples grid where you want to see the gradient.

### Truth JSON shape

```json
{
  "recipe": "ecoli_glucose_baseline",
  "seed": 42,
  "organism": "E. coli K-12",
  "parameters": {
    "mu_max_1_per_h": 0.78,
    "Ks_g_per_L": 0.05,
    "Yxs_g_per_g": 0.48,
    "ms_g_per_g_per_h": 0.025,
    "alpha_g_per_g": 0.18,
    "beta_g_per_g_per_h": 0.022,
    "feed_start_h": 8.2,
    "induction_h": 12.0
  },
  "truth_metrics": {
    "mu_max_observed_1_per_h": 0.76,
    "peak_OUR_mmol_per_L_per_h": 142.0,
    "final_product_g_per_L": 6.4,
    "Yxs_observed_g_per_g": 0.47,
    "productivity_g_per_L_per_h": 0.14
  },
  "pathologies": []
}
```

Derived-metric tests assert `abs(computed - truth) / truth < tolerance` (typical tolerance 5%; tighter for direct integrals like total carbon consumed).

## Test integration

- **Quality rules (#171):** parametric pytest fixture loads each pathology recipe, runs full ingestion, asserts `validation_flags` match expectations.
- **Derived metrics (#177):** generate a 5-run set from `ecoli_glucose_baseline`, run `compute_for_run` on each, assert each derived metric lies within tolerance of the truth JSON.
- **Comparison UI (#178, #179):** seed dev DB with `comparison_25run_screen` campaign via a fixture script; run Playwright/manual passes against both views; verify visual axis-sharing works.
- **Mass-balance unit tests** (within the generator): the generator itself ships pytest assertions that mass balance closes on its own output — protects against drift in the simulator.

## Migration plan for existing data

1. Keep `backend/sample-data/synthetic_data_0[1-6].csv` in place for tests that already depend on the byte-shape (do not break passing tests).
2. Generate new artifacts into `backend/sample-data/v2/` so the directories don't collide.
3. Migrate ingestion tests to v2 data one-at-a-time; once all green, delete v1 data in a separate PR.

## Recommended sequencing

The synthetic data work should land **before #171** because the quality-rule test fixtures depend on the pathology recipes. Two options:

- **Option A (recommended):** open a new issue `Add first-principles synthetic data generator` as **step 0.5** of v0.2 (after housekeeping, before #171). Generator PR is small-to-medium, well-scoped, and produces immediately-useful artifacts.
- **Option B:** bundle the generator into #171's PR. Risks bloating the rule-engine PR and tangling review.

Recommend Option A.

---

## Appendix — coordination issue body sketch

```
# [coordination] v0.2 — comparison & quality

> Single source of truth. Updated as the queue drains. Body supersedes any earlier comments.

## Milestone purpose

v0.2 lands rules engine, persisted derived metrics, and the comparison-UI views on top of the v0.1 data-trust foundation. Curated Measurement remains the public read surface.

## Status

Merged: (none yet)
Current: <issue number>
In flight: <issue number>
Open (waiting): #171 → step-0.5-synthetic-data → #177 → #178 → #179
Closed during scoping: #175 (substantively shipped in PR #326), #176 (substantively shipped in PR #326)

## Execution Order (authoritative)

0. Housekeeping (no PR): close #175, #176; create milestone; open this issue.
0.5. Synthetic data generator (new issue): first-principles bioprocess simulator + pathology library.
1. #171 — quality rules engine.
2. #177 — derived metrics storage.
3. #178 — small multiples grid view.
4. #179 — overlay chart + view-mode toggle.

## Operating rules
(verbatim from #286 — see fermplot_v0.2_plan.md)

## Stop conditions
(verbatim from #286)
```
