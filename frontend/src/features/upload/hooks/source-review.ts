import { hashKey, type QueryClient, type QueryKey } from '@tanstack/react-query';
import { z } from 'zod';
import type { PendingReview, ReviewTracker } from '@/lib/api/endpoints/source-files';
import {
  readSessionJson,
  removeSession,
  signedInStorageKey,
  writeSessionJson,
} from '@/lib/storage';
import { IgnoreReasonSchema } from '@/lib/validation/source-profiles.schema';

export const reviewKey = (scopeKey: string, id: string) => ['layout-job', scopeKey, id] as const;

export function trackReview(
  client: QueryClient,
  scopeKey: string,
  id: string,
  request: QueryKey
): ReviewTracker {
  const key = reviewKey(scopeKey, id);
  const slot = signedInStorageKey(scopeKey, hashKey(request));
  const saved = readSessionJson(slot);
  let job = typeof saved === 'string' ? saved : null;
  return {
    resume: job,
    progress: (pending) => {
      if (pending) {
        job = pending.job_id;
        writeSessionJson(slot, job);
        client.setQueryData(key, pending);
      } else if (job) {
        removeSession(slot);
        client.setQueryData<PendingReview | null>(key, (current) =>
          current?.job_id === job ? null : current
        );
      }
    },
  };
}

const ChannelEdit = z.discriminatedUnion('action', [
  z.object({ action: z.literal('ignore'), reason: IgnoreReasonSchema }),
  z.object({
    action: z.literal('metric'),
    metric: z.object({ id: z.string(), code: z.string(), name: z.string() }).nullable(),
    unitId: z.string().nullable(),
  }),
]);

const SavedReview = z.object({
  name: z.string(),
  stagedId: z.string(),
  timezone: z.string(),
  choice: z.object({ sheet: z.string().nullable(), headerRow: z.number().nullable() }),
  answered: z.record(z.string(), z.record(z.string(), z.string())),
  creating: z.boolean(),
  edited: z.record(z.string(), z.record(z.string(), ChannelEdit)),
});
export type SavedLayoutReview = z.infer<typeof SavedReview>;

export function reviewSlot(scopeKey: string) {
  return signedInStorageKey(scopeKey, 'layout-review');
}

export function savedReview(scopeKey: string) {
  return SavedReview.safeParse(readSessionJson(reviewSlot(scopeKey))).data;
}
