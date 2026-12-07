import { z } from 'zod';
import {
  BalanceMethodSchema,
  BalanceReasonSchema,
  OutcomeSchema,
} from './retained-response-result.schema';

const NullableNumber = z.number().nullable();

export const BalancePreviewResultSchema = z
  .object({
    method: BalanceMethodSchema,
    outcome: z.enum([...OutcomeSchema.options, 'bounded']),
    value: NullableNumber,
    reason: BalanceReasonSchema.nullable(),
    role: z.string().nullable(),
    time_hours: NullableNumber,
    bounds: z.object({ lower: NullableNumber, upper: NullableNumber }).nullable(),
    actual_start_hours: NullableNumber,
    actual_end_hours: NullableNumber,
    fit: z.object({ standard_error: z.number().nonnegative().nullable() }).nullable(),
    interval_withheld: z.literal('not_propagated_through_balance').nullable(),
    repeat_disagreements: z.record(z.string(), z.array(z.object({}))),
  })
  .refine(
    ({ outcome, value, bounds }) =>
      (outcome === 'value') === (value !== null) && (outcome === 'bounded') === (bounds !== null),
    'The balance outcome must match its value or bounds.'
  );

export type BalancePreviewResult = z.infer<typeof BalancePreviewResultSchema>;
