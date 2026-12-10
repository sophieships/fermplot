// A preset is a list of metric codes (`docs/contracts/metric-identity.md`), not a query
// over `measurement_category`: Growth wants titer, a product metric, beside VCD.

export const METRIC_PRESET_IDS = ['growth', 'metabolites', 'process', 'gases', 'custom'] as const;

export type MetricPresetId = (typeof METRIC_PRESET_IDS)[number];

export const DEFAULT_METRIC_PRESET: MetricPresetId = 'growth';

export const MAX_PLOTTED_METRICS = 12;

export const METRICS_PARAM = 'metrics';
export const PRESET_PARAM = 'preset';
export const SHOW_ALL_PARAM = 'all';

export interface MetricPreset {
  id: MetricPresetId;
  label: string;
  members: readonly string[];
}

export const METRIC_PRESETS: readonly MetricPreset[] = [
  {
    id: 'growth',
    label: 'Growth',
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
    members: [
      'glucose',
      'lactate_conc',
      'glutamine_conc',
      'ammonia_conc',
      'osmolality',
      'methanol_conc',
      'glycerol_conc',
      'acetate_conc',
      'ethanol_conc',
      'lactose_conc',
    ],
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
  // Custom has no members: it is what the control reads when the chips match no preset.
  { id: 'custom', label: 'Custom', members: [] },
];

export function metricPreset(id: MetricPresetId): MetricPreset {
  const preset = METRIC_PRESETS.find((entry) => entry.id === id);
  if (!preset) throw new Error(`unknown metric preset: ${id}`);
  return preset;
}

export function offeredPresets(current: MetricPresetId): readonly MetricPreset[] {
  return METRIC_PRESETS.filter((entry) => entry.id !== 'custom' || current === 'custom');
}

export function parseMetricPreset(value: string | null): MetricPresetId {
  return METRIC_PRESET_IDS.find((id) => id === value) ?? DEFAULT_METRIC_PRESET;
}

export function resolvePreset(
  id: MetricPresetId,
  availableCodes: readonly string[]
): readonly string[] {
  const available = new Set(availableCodes);
  return metricPreset(id)
    .members.filter((code) => available.has(code))
    .slice(0, MAX_PLOTTED_METRICS);
}

export function defaultSelection(
  id: MetricPresetId,
  availableCodes: readonly string[]
): readonly string[] {
  const resolved = resolvePreset(id, availableCodes);
  return id === DEFAULT_METRIC_PRESET && resolved.length === 0
    ? availableCodes.slice(0, DEFAULT_FALLBACK_PANELS)
    : resolved;
}

export const DEFAULT_FALLBACK_PANELS = 4;

// Equality against the resolved preset, not its written members: a run carrying three of
// Growth's six is showing Growth.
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
