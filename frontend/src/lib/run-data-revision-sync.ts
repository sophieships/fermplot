import { z } from 'zod';
import { type DataRevision, DataRevisionSchema } from '@/lib/validation/common.schema';

export const RUN_DATA_REVISION_CHANNEL = 'fermplot.run-data-revisions.v1';

const RunDataRevisionMessageSchema = z.object({
  scopeKey: z.string().min(1),
  runId: z.string().min(1),
  dataRevision: DataRevisionSchema,
});

export type RunDataRevisionMessage = z.infer<typeof RunDataRevisionMessageSchema>;

export function parseRunDataRevisionMessage(value: unknown): RunDataRevisionMessage | null {
  const parsed = RunDataRevisionMessageSchema.safeParse(value);
  return parsed.success ? parsed.data : null;
}

/** Compare canonical decimal strings without losing precision to JavaScript numbers. */
export function isNewerDataRevision(candidate: DataRevision, current: DataRevision): boolean {
  return (
    candidate.length > current.length ||
    (candidate.length === current.length && candidate > current)
  );
}
