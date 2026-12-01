import { z } from 'zod';
import { UuidSchema } from './common.schema';

export const UploadDestinationSchema = z
  .object({ experiment_id: UuidSchema, unit_id: UuidSchema })
  .strict();

export type UploadDestination = z.infer<typeof UploadDestinationSchema>;
