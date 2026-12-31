import {
  hashKey,
  type QueryClient,
  type QueryKey,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query';
import { z } from 'zod';
import {
  type PendingReview,
  type ReviewTracker,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import {
  readSessionJson,
  removeSession,
  signedInStorageKey,
  writeSessionJson,
} from '@/lib/storage';
import { IgnoreReasonSchema } from '@/lib/validation/source-profiles.schema';

export const reviewKey = (scopeKey: string, id: string) => ['layout-job', scopeKey, id] as const;

const jobSlot = (scope: string, id: string) => signedInStorageKey(scope, 'layout-job:' + id);
const stored = z.object({ job: z.string(), request: z.string() });

export function useReplaceReview(scope: string, id: string | null) {
  const client = useQueryClient();
  const cancel = useMutation({
    mutationFn: ([file, job]: [string, string]) => sourceFilesAPI.cancelReview(file, job),
  });
  return () => {
    if (!id) return;
    const key = reviewKey(scope, id);
    const current = client.getQueryData<PendingReview>(key);
    if (!current) return;
    client.setQueryData(key, null);
    removeSession(jobSlot(scope, id));
    cancel.mutate([id, current.job_id]);
  };
}

export function trackReview(
  client: QueryClient,
  scopeKey: string,
  id: string,
  request: QueryKey
): ReviewTracker {
  const key = reviewKey(scopeKey, id);
  const slot = jobSlot(scopeKey, id);
  const hash = hashKey(request);
  const saved = stored.safeParse(readSessionJson(slot)).data;
  let job = saved?.request === hash ? saved.job : null;
  return {
    resume: job,
    progress: (pending, retain) => {
      if (pending) {
        job = pending.job_id;
        writeSessionJson(slot, { job, request: hash });
        client.setQueryData(key, pending);
      } else if (job) {
        if (!retain && stored.safeParse(readSessionJson(slot)).data?.job === job)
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

const Base = z.object({
  name: z.string(),
  stagedId: z.string(),
  timezone: z.string(),
});
const Schema = Base.extend({
  worksheet: z.object({ name: z.string(), choices: z.array(z.string()) }).nullable(),
  corrections: z.record(z.string(), z.string()),
});
export type SavedSchema = z.infer<typeof Schema>;
const SavedReview = Base.extend({
  choice: z.object({ sheet: z.string().nullable(), headerRow: z.number().nullable() }),
  answered: z.record(z.string(), z.record(z.string(), z.string())),
  profileName: z.string(),
  route: z.union([
    z.literal('matches'),
    z.literal('new'),
    z.object({
      id: z.string(),
      name: z.string(),
      revision: z.object({ id: z.string(), revision_number: z.number() }),
    }),
  ]),
  edited: z.record(z.string(), z.record(z.string(), ChannelEdit)),
});
export type SavedLayoutReview = z.infer<typeof SavedReview>;

export function reviewSlot(scopeKey: string) {
  return signedInStorageKey(scopeKey, 'layout-review');
}

export function savedReview(scopeKey: string) {
  return SavedReview.or(Schema).safeParse(readSessionJson(reviewSlot(scopeKey))).data;
}
