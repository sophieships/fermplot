import { z } from 'zod';

export const UuidSchema = z.string().uuid();
export const CountSchema = z.number().int().nonnegative();
export const PageSchema = z.object({
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
});
const POSTGRES_BIGINT_MAX_DECIMAL = '9223372036854775807';
export const DataRevisionSchema = z
  .string()
  .regex(/^(0|[1-9][0-9]*)$/)
  .refine(
    (value) =>
      value.length < POSTGRES_BIGINT_MAX_DECIMAL.length ||
      (value.length === POSTGRES_BIGINT_MAX_DECIMAL.length && value <= POSTGRES_BIGINT_MAX_DECIMAL),
    {
      message: 'data_revision exceeds PostgreSQL BIGINT',
    }
  );
export const RunDataRevisionSchema = z.object({
  run_id: UuidSchema,
  data_revision: DataRevisionSchema,
});
// Require timezone offset to prevent silent failures from mixed timezone/naive datetimes
export const DatetimeSchema = z.string().datetime({ offset: true });

/** The receipt a workspace command answers: the operation it ran and the record it committed. */
export function commandReceiptSchema<
  const Operations extends readonly [string, ...string[]],
  const Kinds extends readonly [string, ...string[]],
>(operations: Operations, kinds: Kinds) {
  return z.object({
    receipt_id: UuidSchema,
    operation: z.enum(operations),
    idempotency_key: z.string().min(1),
    status_code: z.number().int(),
    committed_at: DatetimeSchema,
    result: z
      .object({
        kind: z.enum(kinds),
        id: UuidSchema,
        data_revision: DataRevisionSchema,
      })
      .strict(),
  });
}

export const QualitySchema = z.enum(['good', 'suspect', 'bad']);

export type Quality = z.infer<typeof QualitySchema>;
export type DataRevision = z.infer<typeof DataRevisionSchema>;

type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };
export const JsonValueSchema: z.ZodType<JsonValue> = z.lazy(() =>
  z.union([
    z.string(),
    z.number(),
    z.boolean(),
    z.null(),
    z.array(JsonValueSchema),
    z.record(z.string(), JsonValueSchema),
  ])
);
