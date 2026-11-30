import { z } from 'zod';

export const StoredWarningsSchema = z.array(
  z.object({
    code: z.string().min(1),
    message: z.string().min(1),
    detail: z.record(z.string(), z.unknown()).nullish(),
  })
);

export type StoredWarnings = z.output<typeof StoredWarningsSchema>;
