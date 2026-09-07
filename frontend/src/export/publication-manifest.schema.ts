import { z } from 'zod';
import {
  ArtifactAttributionSchema,
  ArtifactKindNameSchema,
  ArtifactPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import { DatetimeSchema, UuidSchema } from '@/lib/validation/common.schema';
import {
  ManifestCitationSchema,
  ManifestCoverageSchema,
  ManifestWarningSchema,
} from '@/lib/validation/reports.schema';

/**
 * Mirrors `backend/app/schemas/report_publication.py`. The shared fixtures under
 * `docs/contracts/fixtures/report-publications/` are validated by both sides.
 */
export const PUBLICATION_RENDERER_PROFILE = 'publication-v1';
const PUBLICATION_ITEM_MAX = 24;
const DIGEST = /^[0-9a-f]{64}$/;
const ITEM_KEY = /^[A-Za-z0-9_-]{1,64}$/;
const DigestSchema = z.string().regex(DIGEST);

const PublicationLayoutSchema = z
  .object({ width: z.enum(['full', 'half']), page_break_before: z.boolean() })
  .strict();

export const PublicationItemSchema = z
  .object({
    position: z
      .number()
      .int()
      .min(0)
      .max(PUBLICATION_ITEM_MAX - 1),
    item_key: z.string().regex(ITEM_KEY),
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    materialization_id: UuidSchema,
    kind: ArtifactKindNameSchema,
    title: z.string().min(1).max(200),
    caption: z.string().min(1).max(500).nullable(),
    layout: PublicationLayoutSchema,
    definition_hash: DigestSchema,
    payload_hash: DigestSchema,
    presentation_hash: DigestSchema,
    input_vector_hash: DigestSchema,
    payload: ArtifactPayloadSchema,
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
  .strict()
  .refine((item) => item.payload.kind === item.kind, {
    message: "An item's payload must be of the item's kind",
  });

const PublicationEvidenceSchema = z
  .object({
    runs: z
      .array(z.object({ run_id: UuidSchema, data_revision: z.string() }).strict())
      .min(1)
      .max(512),
    catalogue_epoch: z.string(),
    catalog_fingerprint: DigestSchema,
    experiments: z
      .array(z.object({ experiment_id: UuidSchema, context_revision: z.string() }).strict())
      .max(12),
    conditions: z
      .array(
        z
          .object({
            run_id: UuidSchema,
            sample_role: z.enum(['treatment', 'control', 'blank', 'unclassified']).nullable(),
            block_label: z.string().min(1).max(120).nullable(),
          })
          .strict()
      )
      .max(512),
    specs: z
      .array(
        z
          .object({
            response_id: UuidSchema,
            spec_version_id: UuidSchema,
            spec_digest: DigestSchema,
            method: z.string().min(1).max(64),
          })
          .strict()
      )
      .max(12),
    sources: z
      .array(z.object({ data_source_id: UuidSchema, source_sha256: DigestSchema }).strict())
      .max(1024),
  })
  .strict();

const PublicationCountsSchema = z
  .object({
    items: z.number().int().min(1).max(PUBLICATION_ITEM_MAX),
    chart_panels: z.number().int().min(0).max(24),
    retained_points: z.number().int().min(0).max(96_000),
    payload_bytes: z
      .number()
      .int()
      .min(1)
      .max(16 * 1024 * 1024),
    warnings: z.number().int().min(0),
  })
  .strict();

const AcknowledgementSchema = z
  .object({
    subject: z.enum(['narrative', 'sources_and_quality', 'warnings', 'pins']),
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
    board_revision: z.number().int().min(1),
    edition: z.number().int().min(1),
    title: z.string().min(1).max(200),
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
  .strict()
  .refine((manifest) => manifest.items.every((item, index) => item.position === index), {
    message: 'Items must be ordered by position from zero without gaps',
  });

export type PublicationManifest = z.infer<typeof PublicationManifestSchema>;
export type PublicationItem = z.infer<typeof PublicationItemSchema>;
