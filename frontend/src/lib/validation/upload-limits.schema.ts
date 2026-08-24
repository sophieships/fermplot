import { z } from 'zod';

/**
 * What the upload route accepts, as the route itself reports it.
 *
 * Fetched rather than restated in the client: a hint that drifts from the server's check
 * is worse than no hint, because it promises an upload that then fails after the whole
 * file has been sent.
 */
export const UploadLimitsSchema = z.object({
  max_file_size_bytes: z.number().int().positive(),
  accepted_extensions: z.array(z.string().min(1)),
  accepted_media_types: z.array(z.string().min(1)),
});

export type UploadLimits = z.infer<typeof UploadLimitsSchema>;
