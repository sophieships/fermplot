import { z } from 'zod';
import { ValidationError } from './errors';

const StoredWarningsSchema = z.array(
  z.object({
    code: z.string().min(1),
    message: z.string().min(1),
    detail: z.record(z.string(), z.unknown()).nullish(),
  })
);

export function readStoredWarnings(warnings: Record<string, unknown>[]) {
  const parsed = StoredWarningsSchema.safeParse(warnings);
  if (!parsed.success) throw new ValidationError('Response validation failed', parsed.error);
  return parsed.data;
}
