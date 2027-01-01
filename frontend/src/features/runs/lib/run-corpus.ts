export const CORPUS_DETAILS = [
  ['program', 'Program'],
  ['site', 'Site'],
  ['scale_l', 'Scale (L)'],
  ['product', 'Product'],
  ['campaign', 'Campaign'],
] as const;

export const OPTIONAL_DETAILS = [
  ['template_name', 'Run template'],
  ['template_revision', 'Template version'],
  ['medium', 'Medium'],
  ['temperature_c', 'Target temperature (°C)'],
  ['ph', 'Target pH'],
  ['agitation_rpm', 'Target agitation (rpm)'],
  ['planned_feeds', 'Planned feeds'],
  ['planned_sampling_times', 'Sampling times'],
  ['planned_metrics', 'Planned metrics and units'],
  ['design_conditions', 'Source design factors'],
  ['tags', 'Tags'],
  ['source_file', 'Source file'],
  ['synthetic', 'Synthetic'],
] as const;

// Run `metadata` is untyped JSON: anything not a non-blank string or a finite number is
// absent, not `[object Object]` or `NaN`.
export function corpusValue(
  metadata: Record<string, unknown> | null | undefined,
  key: string
): string | null {
  const value = metadata?.[key];
  if (typeof value === 'string') return value.trim() || null;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}
