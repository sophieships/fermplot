import { z } from 'zod';

/**
 * Fetched from the route, not restated here: a limit that drifts from the server's check
 * promises an upload that fails after the whole file has been sent.
 */
export const UploadLimitsSchema = z.object({
  max_file_size_bytes: z.number().int().positive(),
  accepted_extensions: z.array(z.string().min(1)),
  accepted_media_types: z.array(z.string().min(1)),
});

export type UploadLimits = z.infer<typeof UploadLimitsSchema>;
