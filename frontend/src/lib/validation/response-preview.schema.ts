import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';
import { ScientificSpecV1Schema } from './experiment-responses.schema';

export const PREVIEW_REQUEST_BYTES = 64 * 1024;
export const PREVIEW_TOTAL_SECONDS = 10;

export const ResponsePreviewRequestSchema = z
  .object({ run_id: UuidSchema, spec: ScientificSpecV1Schema })
  .strict();

export const PreviewRefusalSchema = z.object({
  detail: z.object({
    metric_code: z.string().optional(),
    code: z.string(),
    scope: z.enum(['workspace', 'principal']).optional(),
    limit: CountSchema.optional(),
  }),
});

export type ResponsePreviewRequest = z.infer<typeof ResponsePreviewRequestSchema>;
