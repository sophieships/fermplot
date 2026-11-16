import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';

const DigestSchema = z.string().regex(/^[0-9a-f]{64}$/);
const RevisionNumberSchema = z.number().int().positive();
const LayoutSchema = z.record(z.string(), JsonValueSchema);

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

const ChannelRulesSchema = z.record(z.string(), ChannelRuleSchema);

export const SourceProfileReferenceSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  revision: z.object({ id: UuidSchema, revision_number: RevisionNumberSchema }),
});

export const SourceProfileMatchSchema = z.object({
  kind: z.enum(['exact', 'partial']),
  profile: SourceProfileReferenceSchema,
  known: z.array(z.string()),
  new: z.array(z.string()),
  absent: z.array(z.string()),
  next_revision: z
    .object({
      source_file_id: UuidSchema,
      timezone: z.string().nullable(),
      layout: LayoutSchema,
      channels: ChannelRulesSchema,
    })
    .nullable(),
});

export const SourceProfileReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.enum([
    'source_profiles.create',
    'source_profiles.propose_revision',
    'source_profiles.approve_revision',
    'source_profiles.reject_revision',
    'source_profiles.retire',
  ]),
  idempotency_key: z.string().min(1),
  status_code: z.number().int(),
  committed_at: DatetimeSchema,
  result: z
    .object({
      kind: z.enum(['source_profile', 'source_profile_revision']),
      id: UuidSchema,
      record_revision: z.string().regex(/^(0|[1-9][0-9]*)$/),
    })
    .strict(),
});

const RevisionSummarySchema = z.object({
  id: UuidSchema,
  revision_number: RevisionNumberSchema,
  state: z.enum(['proposed', 'approved', 'rejected']),
  example_timezone: z.string().nullable(),
  proposed_by: z.string(),
  proposed_at: DatetimeSchema,
  decided_by: z.string().nullable(),
  decided_at: DatetimeSchema.nullable(),
});

const SourceProfileSummarySchema = z.object({
  id: UuidSchema,
  name: z.string(),
  record_revision: z.number().int().positive(),
  created_by: z.string(),
  created_at: DatetimeSchema,
  retired_at: DatetimeSchema.nullable(),
  latest_approved_revision_id: UuidSchema.nullable(),
});

export const SourceProfileSchema = SourceProfileSummarySchema.extend({
  revisions: z.array(RevisionSummarySchema.extend({ source_count: CountSchema })),
});

export const SourceProfilePageSchema = z.object({
  schema_version: z.literal(1),
  items: z.array(SourceProfileSummarySchema),
  next_cursor: z.string().nullable(),
});

export const SourceProfileRevisionSchema = RevisionSummarySchema.extend({
  profile_id: UuidSchema,
  layout: LayoutSchema,
  channels: ChannelRulesSchema,
});

export type IgnoreReason = z.infer<typeof IgnoreReasonSchema>;
export type ChannelRules = z.infer<typeof ChannelRulesSchema>;
export type SourceProfileReference = z.infer<typeof SourceProfileReferenceSchema>;
export type SourceProfileMatch = z.infer<typeof SourceProfileMatchSchema>;
export type SourceProfileReceipt = z.infer<typeof SourceProfileReceiptSchema>;
export type SourceProfile = z.infer<typeof SourceProfileSchema>;
export type SourceProfilePage = z.infer<typeof SourceProfilePageSchema>;
export type SourceProfileRevision = z.infer<typeof SourceProfileRevisionSchema>;
