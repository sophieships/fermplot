import { QualitySchema, type Quality } from '@/lib/validation/common.schema';

/**
 * Mirrors `DEFAULT_QUALITY_FILTER` in `backend/app/core/quality.py`: the set both plot
 * endpoints and a default analysis run apply when the caller names none. Widening it here
 * without widening the backend constant makes the client disagree with the server about
 * what a default read holds (`docs/contracts/run-data.md`).
 */
export const DEFAULT_QUALITY_FILTER: readonly Quality[] = ['good', 'suspect'];

/** The set that asks for the diagnostic read: every quality, in canonical order. */
export const DIAGNOSTIC_QUALITY_FILTER: readonly Quality[] = QualitySchema.options;

export const QUALITY_LABELS: Record<Quality, string> = {
  good: 'Good',
  suspect: 'Suspect',
  bad: 'Bad',
};

/** The wire form of a quality set: the `?quality=` query value. */
export function qualityParam(qualities: readonly Quality[]): string {
  return qualities.join(',');
}
