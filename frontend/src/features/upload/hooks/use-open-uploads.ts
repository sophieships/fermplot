'use client';

import { useQuery } from '@tanstack/react-query';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { OpenIngestionJobStatusSchema } from '@/lib/validation/ingestion-status.schema';
import type { QueuedUpload } from './use-upload-ingestion';

const OPEN_UPLOAD_LIMIT = 200;

/** The caller's uploads that were still being ingested when this page mounted. */
export function useOpenUploads(scopeKey: string) {
  return useQuery({
    queryKey: ['upload', scopeKey, 'open-ingestions'],
    queryFn: async ({ signal }): Promise<QueuedUpload[]> =>
      (
        await ingestionsAPI.list(
          {
            origin: 'upload',
            started_by_me: true,
            status: OpenIngestionJobStatusSchema.options,
            limit: OPEN_UPLOAD_LIMIT,
          },
          { signal }
        )
      ).jobs.map((job) => ({
        job_id: job.id,
        filename: job.filename ?? job.run_name,
        status: job.status,
        run: null,
        destination: null,
        place: null,
      })),
    // Read once per mount: a job this page queues later already has its own tracker.
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
}
