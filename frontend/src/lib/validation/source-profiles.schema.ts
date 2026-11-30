import { z } from 'zod';
import { UuidSchema } from './common.schema';

const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);
const RevisionNumberSchema = z.number().int().positive();

export const IgnoreReasonSchema = z.enum(['setpoint', 'controller_output', 'not_wanted']);

const ChannelRuleSchema = z.discriminatedUnion('action', [
  z.object({
    action: z.literal('metric'),
    metric_id: UuidSchema,
    unit_id: UuidSchema,
    metric_fingerprint: DigestSchema.nullable().optional(),
    unit_fingerprint: DigestSchema.nullable().optional(),
  }),
  z.object({ action: z.literal('ignore'), reason: IgnoreReasonSchema }),
]);

export const ChannelRulesSchema = z.record(z.string(), ChannelRuleSchema);

export const SourceProfileReferenceSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  revision: z.object({ id: UuidSchema, revision_number: RevisionNumberSchema }),
});

export type IgnoreReason = z.infer<typeof IgnoreReasonSchema>;
export type ChannelRules = z.infer<typeof ChannelRulesSchema>;
export type SourceProfileReference = z.infer<typeof SourceProfileReferenceSchema>;
