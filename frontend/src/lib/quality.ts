import { type Quality, QualitySchema } from '@/lib/validation/common.schema';

/**
 * Widening this without widening the server's default makes the client disagree with the
 * server about what a default read holds (`docs/contracts/run-data.md`).
 */
export const DEFAULT_QUALITY_FILTER: readonly Quality[] = ['good', 'suspect'];

/** The set that asks for the diagnostic read: every quality, in canonical order. */
export const DIAGNOSTIC_QUALITY_FILTER: readonly Quality[] = QualitySchema.options;

/** The wire form of a quality set: the `?quality=` query value. */
export function qualityParam(qualities: readonly Quality[]): string {
  return qualities.join(',');
}
