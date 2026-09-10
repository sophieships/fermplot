import { z } from 'zod';
import { UnsentRequestError } from './errors';

/** Refuse an invalid body before a request carries its command key. */
export function checked<S extends z.ZodTypeAny>(schema: S, value: z.input<S>): z.output<S> {
  const parsed = schema.safeParse(value);
  if (!parsed.success) {
    throw new UnsentRequestError('This body is not one the server accepts.', parsed.error.issues);
  }
  return parsed.data;
}
