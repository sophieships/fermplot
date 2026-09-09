import { z } from 'zod';
import { DatetimeSchema, RunDataRevisionSchema, UuidSchema } from './common.schema';
import { RevisionSchema } from './experiments.schema';
import { DigestSchema, PreparedSampleRoleSchema } from './prepared-study.schema';
import {
  ArtifactAttributionSchema,
  ArtifactKindNameSchema,
  DataStateReasonSchema,
} from './artifacts.schema';

/**
 * Mirrors `backend/app/schemas/reports.py` and `report_publication.py`. An edition is
 * frozen: the manifest read here is the exact document the export renderer draws, so
 * every field is read from it and nothing is recovered from a current artifact.
 */
export const PUBLICATION_ITEM_MAX = 24;
export const CHART_PANEL_MAX = 24;
export const RETAINED_POINT_MAX = 96_000;
export const PAYLOAD_BYTES_MAX = 16 * 1024 * 1024;
export const PUBLICATION_PAGE_DEFAULT = 25;
export const PUBLICATION_RENDERER_PROFILE = 'publication-v1';
export const PUBLICATION_RENDER_OPTIONS = {
  width: 1024,
  height: 320,
  locale: 'en-US',
  timeZone: 'UTC',
  profile: PUBLICATION_RENDERER_PROFILE,
} as const;
export const CAPTION_MAX = 500;
const TITLE_MAX = 200;

/** The request's key pattern is the board's; the frozen manifest admits the wider one. */
const REQUEST_ITEM_KEY = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const MANIFEST_ITEM_KEY = /^[A-Za-z0-9_-]{1,64}$/;

export const ACKNOWLEDGEMENT_SUBJECTS = [
  'narrative',
  'sources_and_quality',
  'warnings',
  'pins',
] as const;

const AcknowledgementSubjectSchema = z.enum(ACKNOWLEDGEMENT_SUBJECTS);
export const SourceStateSchema = z.enum(['current', 'newer', 'unavailable']);
export const PinStateSchema = z.enum(['current', 'newer']);

export const PublicationLayoutSchema = z
  .object({
    width: z.enum(['full', 'half']).default('full'),
    page_break_before: z.boolean().default(false),
  })
  .strict();

export const PublicationCitationPinSchema = z
  .object({
    evidence_item_key: z.string().regex(REQUEST_ITEM_KEY),
    materialization_id: UuidSchema,
  })
  .strict();

export const PublicationItemPinSchema = z
  .object({
    item_key: z.string().regex(REQUEST_ITEM_KEY),
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    materialization_id: UuidSchema,
    caption: z.string().min(1).max(CAPTION_MAX).nullable().default(null),
    layout: PublicationLayoutSchema.default({ width: 'full', page_break_before: false }),
    citations: z.array(PublicationCitationPinSchema).max(256).default([]),
  })
  .strict()
  .superRefine((item, context) => {
    const keys = item.citations.map((citation) => citation.evidence_item_key);
    if (new Set(keys).size !== keys.length) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'Each cited evidence key appears once',
        path: ['citations'],
      });
    }
    if (keys.includes(item.item_key)) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'An item cannot cite itself',
        path: ['citations'],
      });
    }
  });

export const PublicationAcknowledgementsSchema = z
  .object({
    narrative: z.literal(true),
    sources_and_quality: z.literal(true),
    warnings: z.literal(true),
    pins: z.literal(true),
  })
  .strict();

export const ReportPublishRequestSchema = z
  .object({
    title: z.string().min(1).max(TITLE_MAX),
    mode: z.literal('document'),
    items: z.array(PublicationItemPinSchema).min(1).max(PUBLICATION_ITEM_MAX),
    acknowledgements: PublicationAcknowledgementsSchema,
  })
  .strict()
  .superRefine((request, context) => {
    const keys = request.items.map((item) => item.item_key);
    if (new Set(keys).size !== keys.length) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'Each item key appears once',
        path: ['items'],
      });
    }
    const known = new Set(keys);
    for (const item of request.items) {
      for (const citation of item.citations) {
        if (!known.has(citation.evidence_item_key)) {
          context.addIssue({
            code: z.ZodIssueCode.custom,
            message: 'A citation names an item of this publication',
            path: ['items'],
          });
        }
      }
    }
  });

export const ManifestWarningSchema = z
  .object({
    code: z.string().min(1).max(64),
    message: z.string().min(1).max(500),
    item_key: z.string().regex(MANIFEST_ITEM_KEY).nullable().default(null),
    detail: z.record(z.unknown()).default({}),
  })
  .strict();

export const ManifestCitationSchema = z
  .object({
    evidence_item_key: z.string().regex(MANIFEST_ITEM_KEY),
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    materialization_id: UuidSchema,
    payload_hash: DigestSchema,
    label: z.string().min(1).max(120).nullable().default(null),
  })
  .strict();

export const ManifestCoverageSchema = z
  .object({
    cells: z.number().int().nonnegative(),
    cells_with_result: z.number().int().nonnegative(),
    cells_missing: z.number().int().nonnegative(),
  })
  .strict();

/**
 * `payload` stays opaque here and is parsed by the renderer, so an edition written under
 * a payload build this client has no schema for is still readable as an edition: its
 * identity, provenance and pins are shown and only the drawing is reported unsupported.
 */
const PublicationItemSchema = z
  .object({
    position: z
      .number()
      .int()
      .min(0)
      .max(PUBLICATION_ITEM_MAX - 1),
    item_key: z.string().regex(MANIFEST_ITEM_KEY),
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    materialization_id: UuidSchema,
    kind: ArtifactKindNameSchema,
    title: z.string().min(1).max(TITLE_MAX),
    caption: z.string().min(1).max(CAPTION_MAX).nullable().default(null),
    layout: PublicationLayoutSchema,
    definition_hash: DigestSchema,
    payload_hash: DigestSchema,
    presentation_hash: DigestSchema,
    input_vector_hash: DigestSchema,
    payload: z.record(z.unknown()),
    warnings: z.array(ManifestWarningSchema).max(64),
    captured_renderer_profile: z.string().min(1).max(32),
    captured_renderer_build: z.string().min(1).max(64),
    captured_at: DatetimeSchema,
    input_manifest_id: UuidSchema.nullable().default(null),
    author: ArtifactAttributionSchema.nullable().default(null),
    authorship: z.enum(['human', 'agent']).nullable().default(null),
    citations: z.array(ManifestCitationSchema).max(256).default([]),
    coverage: ManifestCoverageSchema.nullable().default(null),
  })
  .strict();

const ContextPinSchema = z
  .object({ experiment_id: UuidSchema, context_revision: RevisionSchema })
  .strict();

const ConditionPinSchema = z
  .object({
    run_id: UuidSchema,
    sample_role: PreparedSampleRoleSchema.nullable(),
    block_label: z.string().min(1).max(120).nullable().default(null),
  })
  .strict();

const SpecPinSchema = z
  .object({
    response_id: UuidSchema,
    spec_version_id: UuidSchema,
    spec_digest: DigestSchema,
    method: z.string().min(1).max(64),
  })
  .strict();

const SourcePinSchema = z
  .object({ data_source_id: UuidSchema, source_sha256: DigestSchema })
  .strict();

const PublicationEvidenceSchema = z
  .object({
    runs: z.array(RunDataRevisionSchema).max(512),
    catalogue_epoch: RevisionSchema,
    catalog_fingerprint: DigestSchema,
    experiments: z.array(ContextPinSchema).max(12),
    conditions: z.array(ConditionPinSchema).max(512),
    specs: z.array(SpecPinSchema).max(12),
    sources: z.array(SourcePinSchema).max(1024),
  })
  .strict();

const PublicationCountsSchema = z
  .object({
    items: z.number().int().min(1).max(PUBLICATION_ITEM_MAX),
    chart_panels: z.number().int().min(0).max(CHART_PANEL_MAX),
    retained_points: z.number().int().min(0).max(RETAINED_POINT_MAX),
    payload_bytes: z.number().int().min(1).max(PAYLOAD_BYTES_MAX),
    warnings: z.number().int().nonnegative(),
  })
  .strict();

const AcknowledgementSchema = z
  .object({
    subject: AcknowledgementSubjectSchema,
    acknowledged_by: ArtifactAttributionSchema,
    acknowledged_at: DatetimeSchema,
  })
  .strict();

export const PublicationManifestSchema = z
  .object({
    schema_version: z.literal(1),
    manifest_kind: z.literal('publication:v1'),
    publication_id: UuidSchema,
    workspace_id: UuidSchema,
    board_id: UuidSchema,
    board_revision: z.number().int().positive(),
    edition: z.number().int().positive(),
    title: z.string().min(1).max(TITLE_MAX),
    mode: z.literal('document').default('document'),
    items: z.array(PublicationItemSchema).min(1).max(PUBLICATION_ITEM_MAX),
    evidence: PublicationEvidenceSchema,
    counts: PublicationCountsSchema,
    warnings: z.array(ManifestWarningSchema).max(256),
    acknowledgements: z.array(AcknowledgementSchema).length(4),
    authors: z.array(ArtifactAttributionSchema).max(64),
    publisher: ArtifactAttributionSchema,
    published_at: DatetimeSchema,
    renderer_profile: z.literal(PUBLICATION_RENDERER_PROFILE),
  })
  .strict();

export const PublicationSourceStatusSchema = z
  .object({
    source_state: SourceStateSchema,
    definition_state: PinStateSchema,
    evidence_state: PinStateSchema,
    reasons: z.array(DataStateReasonSchema).default([]),
  })
  .strict();

export const ReportPublicationReadSchema = z
  .object({
    id: UuidSchema,
    board_id: UuidSchema,
    board_revision: z.number().int().positive(),
    edition_number: z.number().int().positive(),
    title: z.string(),
    mode: z.literal('document'),
    item_count: z.number().int().min(1).max(PUBLICATION_ITEM_MAX),
    chart_panel_count: z.number().int().nonnegative(),
    retained_point_count: z.number().int().nonnegative(),
    catalogue_epoch: z.number().int().nonnegative(),
    manifest_bytes: z.number().int().positive(),
    manifest_hash: DigestSchema,
    renderer_profile: z.string().min(1),
    publisher: ArtifactAttributionSchema,
    published_at: DatetimeSchema,
    source_status: PublicationSourceStatusSchema,
  })
  .strict();

export const ReportPublicationDetailSchema = z
  .object({
    schema_version: z.literal(1),
    publication: ReportPublicationReadSchema,
    manifest: PublicationManifestSchema,
  })
  .strict();

export const ReportPublicationPageSchema = z
  .object({
    schema_version: z.literal(1),
    items: z.array(ReportPublicationReadSchema),
    next_cursor: z.string().nullable(),
  })
  .strict();

export const ReportPublicationReceiptSchema = z
  .object({
    receipt_id: UuidSchema,
    operation: z.string().min(1),
    idempotency_key: z.string().min(1),
    status_code: z.number().int(),
    committed_at: DatetimeSchema,
    result: z
      .object({
        kind: z.literal('report_publication'),
        id: UuidSchema,
        record_revision: RevisionSchema,
      })
      .strict(),
  })
  .strict();

export type AcknowledgementSubject = z.infer<typeof AcknowledgementSubjectSchema>;
export type SourceState = z.infer<typeof SourceStateSchema>;
export type PinState = z.infer<typeof PinStateSchema>;
export type PublicationLayout = z.infer<typeof PublicationLayoutSchema>;
export type PublicationCitationPin = z.infer<typeof PublicationCitationPinSchema>;
export type PublicationItemPin = z.infer<typeof PublicationItemPinSchema>;
export type PublicationAcknowledgements = z.infer<typeof PublicationAcknowledgementsSchema>;
export type ReportPublishRequest = z.infer<typeof ReportPublishRequestSchema>;
export type ManifestWarning = z.infer<typeof ManifestWarningSchema>;
export type ManifestCitation = z.infer<typeof ManifestCitationSchema>;
export type ManifestCoverage = z.infer<typeof ManifestCoverageSchema>;
export type PublicationItem = z.infer<typeof PublicationItemSchema>;
export type PublicationEvidence = z.infer<typeof PublicationEvidenceSchema>;
export type PublicationCounts = z.infer<typeof PublicationCountsSchema>;
export type PublicationManifest = z.infer<typeof PublicationManifestSchema>;
export type PublicationSourceStatus = z.infer<typeof PublicationSourceStatusSchema>;
export type ReportPublicationRead = z.infer<typeof ReportPublicationReadSchema>;
export type ReportPublicationDetail = z.infer<typeof ReportPublicationDetailSchema>;
export type ReportPublicationPage = z.infer<typeof ReportPublicationPageSchema>;
export type ReportPublicationReceipt = z.infer<typeof ReportPublicationReceiptSchema>;
