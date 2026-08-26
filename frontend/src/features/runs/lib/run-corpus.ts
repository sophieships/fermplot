/**
 * The corpus facets a run carries in its metadata bag, and how they are read.
 *
 * Shared by the header's fact row and the Overview tab's Details card, so the two cannot
 * disagree about which fields are corpus facts or how a missing one reads.
 */

/** Each facet's wire key and what Details calls it. */
export const CORPUS_DETAILS = [
  ['program', 'Program'],
  ['site', 'Site'],
  ['scale_l', 'Scale (L)'],
  ['organism', 'Organism'],
  ['product', 'Product'],
  ['campaign', 'Campaign'],
] as const;

/**
 * One corpus field as text, or null when the run does not carry it.
 *
 * `run_metadata` is an untyped JSON column, so a value is whatever the ingest wrote:
 * anything that is not a non-blank string or a finite number is treated as absent rather
 * than stringified into `[object Object]` or `NaN`.
 */
export function corpusValue(
  metadata: Record<string, unknown> | null | undefined,
  key: string
): string | null {
  const value = metadata?.[key];
  if (typeof value === 'string') return value.trim() || null;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}
