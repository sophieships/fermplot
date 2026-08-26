/**
 * The metric presets the Data tab opens on, and the rule for resolving one against a run.
 *
 * A preset is a **curated list of metric identities**, not a query over a family field.
 * The metrics reference has no such field — `measurement_category` says how a number was
 * obtained (`process_variable`, `offline_assay`, `calculated`, `derived`), not what part
 * of the process it describes — and the lists cut across it anyway: Growth wants titer,
 * which is a product metric, beside viable cell density and viability.
 *
 * So the lists are written down here, by metric code
 * (`docs/contracts/metric-identity.md`), and a member the run does not carry is simply
 * skipped. A run that maps three of Growth's six gets three panels; a run that maps none
 * of them falls back to its first few metrics rather than to an empty grid.
 */

/** Every preset id, in the order the segmented control shows them. */
export const METRIC_PRESET_IDS = [
  'growth',
  'metabolites',
  'process',
  'gases',
  'custom',
] as const;

export type MetricPresetId = (typeof METRIC_PRESET_IDS)[number];

/** The preset the Data tab opens on. Never "show everything" — that is what it replaced. */
export const DEFAULT_METRIC_PRESET: MetricPresetId = 'growth';

/**
 * The most panels one grid draws.
 *
 * Twelve is four rows of three at 1440: past that a reader is scrolling a wall of charts
 * rather than reading a figure, and a linked cursor stops meaning anything because most of
 * the panels it moves on are off screen.
 */
export const MAX_PLOTTED_METRICS = 12;

export interface MetricPreset {
  id: MetricPresetId;
  label: string;
  /** Metric codes, in the order their panels appear. */
  members: readonly string[];
}

export const METRIC_PRESETS: readonly MetricPreset[] = [
  {
    id: 'growth',
    label: 'Growth',
    // The design's four first — viable cell density, viability, titer, IVCD — then the two
    // biomass proxies a run without cell counting carries instead.
    members: [
      'viable_cell_density',
      'viability_percent',
      'product_concentration',
      'ivcd',
      'od_600',
      'dry_cell_weight',
    ],
  },
  {
    id: 'metabolites',
    label: 'Metabolites',
    members: ['glucose', 'lactate_conc', 'glutamine_conc', 'ammonia_conc', 'osmolality'],
  },
  {
    id: 'process',
    label: 'Process',
    members: ['ph', 'do', 'temperature', 'agitation', 'vessel_weight'],
  },
  {
    id: 'gases',
    label: 'Gases',
    members: ['our', 'cer', 'co2_percent', 'o2_percent', 'airflow_lpm'],
  },
  // Not a list: Custom is what the control reads when the chips no longer match any
  // preset, so it is never something a reader selects into.
  { id: 'custom', label: 'Custom', members: [] },
];

export function metricPreset(id: MetricPresetId): MetricPreset {
  const preset = METRIC_PRESETS.find((entry) => entry.id === id);
  if (!preset) throw new Error(`unknown metric preset: ${id}`);
  return preset;
}

/** The preset id named in `?preset=`, or the default for anything else. */
export function parseMetricPreset(value: string | null): MetricPresetId {
  return METRIC_PRESET_IDS.find((id) => id === value) ?? DEFAULT_METRIC_PRESET;
}

/**
 * The preset's members this run actually carries, in preset order, capped.
 *
 * Order is the preset's and not the run's, because the panel order is also the colour
 * order: the same preset on two runs should put the same metric in the same slot wherever
 * both runs carry it.
 */
export function resolvePreset(
  id: MetricPresetId,
  availableCodes: readonly string[]
): readonly string[] {
  const available = new Set(availableCodes);
  return metricPreset(id)
    .members.filter((code) => available.has(code))
    .slice(0, MAX_PLOTTED_METRICS);
}

/**
 * What to plot when the URL names no metrics: the preset, or a fallback.
 *
 * A run of process variables alone resolves Growth to nothing, and an empty grid under a
 * selected preset reads as a failure rather than as "this run has no growth metrics". Its
 * first few metrics are at least a figure, and the chips say which.
 */
export function defaultSelection(
  id: MetricPresetId,
  availableCodes: readonly string[]
): readonly string[] {
  const resolved = resolvePreset(id, availableCodes);
  if (resolved.length > 0) return resolved;
  return availableCodes.slice(0, DEFAULT_FALLBACK_PANELS);
}

/** How many panels a run with nothing in the chosen preset falls back to. */
export const DEFAULT_FALLBACK_PANELS = 4;

/**
 * The preset a selection reads as: the one it matches exactly, or Custom.
 *
 * Set equality against the *resolved* preset, not against its written members: a run that
 * carries three of Growth's six is showing Growth, and calling that Custom would tell the
 * reader they had changed something they had not.
 */
export function presetForSelection(
  selection: readonly string[],
  availableCodes: readonly string[]
): MetricPresetId {
  for (const preset of METRIC_PRESETS) {
    if (preset.id === 'custom') continue;
    const resolved = resolvePreset(preset.id, availableCodes);
    if (resolved.length === 0) continue;
    if (resolved.length !== selection.length) continue;
    if (resolved.every((code) => selection.includes(code))) return preset.id;
  }
  return 'custom';
}
