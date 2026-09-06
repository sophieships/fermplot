import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';
import { DigestSchema } from './prepared-study.schema';
import { ArtifactFreshnessSchema, ArtifactKindNameSchema } from './artifacts.schema';

/**
 * Mirrors `backend/app/schemas/boards.py`. A board holds arrangement, never evidence:
 * every payload, hash and scientific value on this page comes from the artifact graph.
 */
export const BOARD_ITEM_LIMIT = 24;
export const BOARD_PAGE_DEFAULT = 25;
export const CAPTION_MAX = 500;
export const TITLE_MAX = 200;
const ITEM_KEY = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export const BoardModeSchema = z.enum(['grid', 'document']);
const BoardStateSchema = z.enum(['active', 'archived']);
export const BoardItemBindingSchema = z.enum(['current', 'pinned']);
const BoardItemOriginSchema = z.enum(['manual', 'template', 'detached']);
const CitationStateSchema = z.enum(['current', 'older']);
const AuthorshipSchema = z.enum(['human', 'agent']);

const ItemKeySchema = z.string().regex(ITEM_KEY);

const AttributionSchema = z
  .object({
    principal_id: UuidSchema,
    principal_type: z.enum(['user', 'service']),
    actor_name: z.string(),
    credential_kind: z.enum(['session', 'api_key', 'development']),
  })
  .strict();

export const BoardItemLayoutSchema = z
  .object({
    column_span: z.number().int().min(1).max(12).default(12),
    row_span: z.number().int().min(1).max(4).default(1),
  })
  .strict();

export const BoardCitationWriteSchema = z
  .object({ evidence_item_key: ItemKeySchema, materialization_id: UuidSchema })
  .strict();

export const BoardItemWriteSchema = z
  .object({
    item_key: ItemKeySchema,
    artifact_id: UuidSchema,
    binding: BoardItemBindingSchema.default('current'),
    pinned_materialization_id: UuidSchema.nullable().default(null),
    caption: z.string().min(1).max(CAPTION_MAX).nullable().default(null),
    layout: BoardItemLayoutSchema.default({ column_span: 12, row_span: 1 }),
    detached: z.boolean().default(false),
    citations: z.array(BoardCitationWriteSchema).max(256).default([]),
  })
  .strict()
  .superRefine((item, context) => {
    if ((item.binding === 'pinned') !== (item.pinned_materialization_id !== null)) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'A pinned item names exactly one materialization',
        path: ['pinned_materialization_id'],
      });
    }
    const keys = item.citations.map((citation) => citation.evidence_item_key);
    if (new Set(keys).size !== keys.length) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'Each cited evidence key appears once',
        path: ['citations'],
      });
    }
  });

export const BoardDocumentSchema = z
  .object({
    title: z.string().min(1).max(TITLE_MAX),
    mode: BoardModeSchema,
    items: z.array(BoardItemWriteSchema).max(BOARD_ITEM_LIMIT).default([]),
  })
  .strict()
  .superRefine((document, context) => {
    const keys = document.items.map((item) => item.item_key);
    if (new Set(keys).size !== keys.length) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'Each board item key appears once',
        path: ['items'],
      });
    }
  });

const BoardTemplateProvenanceSchema = z
  .object({
    key: z.string(),
    version: z.number().int().positive(),
    hash: DigestSchema,
    slot: z.string().nullable().default(null),
  })
  .strict();

const BoardCitationReadSchema = z
  .object({
    evidence_item_key: z.string(),
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    materialization_id: UuidSchema,
    payload_hash: DigestSchema,
    state: CitationStateSchema,
  })
  .strict();

export const BoardItemReadSchema = z
  .object({
    id: UuidSchema,
    item_key: z.string(),
    position: z.number().int().min(1).max(BOARD_ITEM_LIMIT),
    artifact_id: UuidSchema,
    kind: ArtifactKindNameSchema,
    title: z.string(),
    binding: BoardItemBindingSchema,
    materialization_id: UuidSchema,
    pinned_version_id: UuidSchema.nullable(),
    caption: z.string().nullable(),
    layout: BoardItemLayoutSchema,
    origin: BoardItemOriginSchema,
    template: BoardTemplateProvenanceSchema.nullable(),
    author: AttributionSchema,
    authorship: AuthorshipSchema,
    freshness: ArtifactFreshnessSchema,
    citations: z.array(BoardCitationReadSchema),
    created_at: DatetimeSchema,
  })
  .strict();

export const BoardReadSchema = z
  .object({
    id: UuidSchema,
    title: z.string(),
    mode: BoardModeSchema,
    state: BoardStateSchema,
    record_revision: z.number().int().positive(),
    item_count: z.number().int().min(0).max(BOARD_ITEM_LIMIT),
    template: BoardTemplateProvenanceSchema.nullable(),
    template_bindings: z.record(z.unknown()).nullable(),
    creator: AttributionSchema,
    authorship: AuthorshipSchema,
    created_at: DatetimeSchema,
    archived_at: DatetimeSchema.nullable(),
  })
  .strict();

export const BoardDetailSchema = z
  .object({
    schema_version: z.literal(1),
    board: BoardReadSchema,
    items: z.array(BoardItemReadSchema),
  })
  .strict();

export const BoardPageSchema = z
  .object({
    schema_version: z.literal(1),
    items: z.array(BoardReadSchema),
    next_cursor: z.string().nullable(),
  })
  .strict();

export const BoardReceiptSchema = z
  .object({
    receipt_id: UuidSchema,
    operation: z.string().min(1),
    idempotency_key: z.string().min(1),
    status_code: z.number().int(),
    committed_at: DatetimeSchema,
    result: z
      .object({ kind: z.literal('board'), id: UuidSchema, record_revision: RevisionSchema })
      .strict(),
  })
  .strict();

export type BoardMode = z.infer<typeof BoardModeSchema>;
export type BoardState = z.infer<typeof BoardStateSchema>;
export type BoardItemBinding = z.infer<typeof BoardItemBindingSchema>;
export type BoardItemOrigin = z.infer<typeof BoardItemOriginSchema>;
export type CitationState = z.infer<typeof CitationStateSchema>;
export type Authorship = z.infer<typeof AuthorshipSchema>;
export type BoardItemLayout = z.infer<typeof BoardItemLayoutSchema>;
export type BoardCitationWrite = z.infer<typeof BoardCitationWriteSchema>;
export type BoardItemWrite = z.infer<typeof BoardItemWriteSchema>;
export type BoardDocument = z.infer<typeof BoardDocumentSchema>;
export type BoardTemplateProvenance = z.infer<typeof BoardTemplateProvenanceSchema>;
export type BoardCitationRead = z.infer<typeof BoardCitationReadSchema>;
export type BoardItemRead = z.infer<typeof BoardItemReadSchema>;
export type BoardRead = z.infer<typeof BoardReadSchema>;
export type BoardDetail = z.infer<typeof BoardDetailSchema>;
export type BoardPage = z.infer<typeof BoardPageSchema>;
export type BoardReceipt = z.infer<typeof BoardReceiptSchema>;
