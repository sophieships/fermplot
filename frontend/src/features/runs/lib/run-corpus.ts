export const CORPUS_DETAILS = [
  ['program', 'Program'],
  ['site', 'Site'],
  ['scale_l', 'Scale (L)'],
  ['organism', 'Organism'],
  ['product', 'Product'],
  ['campaign', 'Campaign'],
] as const;

export const OPTIONAL_DETAILS = [
  ['operation_mode', 'Operation mode'],
  ['tags', 'Tags'],
  ['source_file', 'Source file'],
  ['synthetic', 'Synthetic'],
  ['generator_revision', 'Generator revision'],
] as const;

// `run_metadata` is untyped JSON: anything not a non-blank string or a finite number is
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
