import { z } from 'zod';
import { CAPTION_MAX, TITLE_MAX } from './artifacts.schema';
import { UuidSchema } from './common.schema';
import { DEFAULT_PUBLICATION_LAYOUT, PublicationLayoutSchema } from './publication-layout.schema';

/**
 * A board holds arrangement, never evidence: every payload, hash and scientific value on this page comes from the artifact graph.
 */
export const BOARD_ITEM_LIMIT = 24;
export const BOARD_PAGE_DEFAULT = 25;
const ITEM_KEY = /^[a-z0-9][a-z0-9_-]{0,63}$/;

const BoardItemBindingSchema = z.enum(['current', 'pinned']);

const ItemKeySchema = z.string().regex(ITEM_KEY);

const BoardCitationWriteSchema = z
  .object({ evidence_item_key: ItemKeySchema, materialization_id: UuidSchema })
  .strict();

export const BoardItemWriteSchema = z
  .object({
    item_key: ItemKeySchema,
    artifact_id: UuidSchema,
    binding: BoardItemBindingSchema.default('current'),
    pinned_materialization_id: UuidSchema.nullable().default(null),
    caption: z.string().min(1).max(CAPTION_MAX).nullable().default(null),
    layout: PublicationLayoutSchema.default(DEFAULT_PUBLICATION_LAYOUT),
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

export type BoardItemBinding = z.infer<typeof BoardItemBindingSchema>;
export type BoardCitationWrite = z.infer<typeof BoardCitationWriteSchema>;
export type BoardDocument = z.infer<typeof BoardDocumentSchema>;
