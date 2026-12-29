import { z } from 'zod';

export const UuidSchema = z.guid();
export const CountSchema = z.number().int().nonnegative();
export const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);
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

export const QualitySchema = z.enum(['good', 'suspect', 'bad']);
export const ChangeReasonSchema = z.enum([
  'correction',
  'recalibration',
  'data_curation',
  'protocol_update',
  'cleanup',
  'other',
]);
export const ChangeReasonNoteSchema = z.string().trim().min(1).max(500);

export const ChangeReasonSchema = z.enum([
  'correction',
  'recalibration',
  'data_curation',
  'protocol_update',
  'cleanup',
  'other',
]);

export const changeReasonPayloadShape = {
  change_reason: ChangeReasonSchema,
  change_reason_note: z
    .string()
    .trim()
    .max(500)
    .transform((value) => (value.length > 0 ? value : undefined))
    .optional(),
};

export function validateRequiredChangeReason(
  value: { change_reason: z.infer<typeof ChangeReasonSchema>; change_reason_note?: string },
  context: z.RefinementCtx
): void {
  if (value.change_reason === 'other' && !value.change_reason_note) {
    context.addIssue({
      code: 'custom',
      path: ['change_reason_note'],
      message: "change_reason_note is required when change_reason is 'other'",
    });
  }
}

export const ChangeReasonPayloadSchema = z
  .object(changeReasonPayloadShape)
  .superRefine(validateRequiredChangeReason);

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
