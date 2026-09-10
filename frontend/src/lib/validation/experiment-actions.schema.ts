import { z } from 'zod';
import { UuidSchema } from './common.schema';
import { PreparedStudySchema } from './prepared-study.schema';
import {
  ExperimentReceiptSchema,
  ExperimentTypeSchema,
  RevisionSchema,
} from './experiments.schema';
import {
  SampleRoleSchema,
  PlannedUnitSchema,
  ConditionDecimalSchema,
} from './experiment-design.schema';
import { BoundUnitCreateSchema } from './experiment-membership.schema';

const ReasonSchema = z.string().trim().min(1, 'Enter a reason.').max(2000);
export const ExperimentTransitionSchema = z.discriminatedUnion('action', [
  z.object({ action: z.literal('start') }).strict(),
  z
    .object({
      action: z.literal('complete'),
      conclusion: z.string().trim().min(1, 'Enter a conclusion.').max(20000),
      acknowledge_incomplete: z.literal(true).optional(),
      reason: ReasonSchema.optional(),
    })
    .strict(),
  z.object({ action: z.literal('reopen'), reason: ReasonSchema }).strict(),
  z.object({ action: z.literal('archive'), reason: ReasonSchema }).strict(),
  z
    .object({
      action: z.literal('restore'),
      reason: ReasonSchema,
      restore_as: z.enum(['planned', 'active']).optional(),
    })
    .strict(),
  z
    .object({
      action: z.literal('classify_legacy'),
      reason: ReasonSchema,
      target_status: z.enum(['planned', 'active', 'completed', 'archived']),
    })
    .strict(),
]);
export const ReferenceRunAddSchema = z
  .object({
    run_id: UuidSchema,
    label: z.string().trim().min(1, 'Enter a reference label.').max(120),
    position: z.number().int().min(1).max(2147483647),
  })
  .strict();
const PageSchema = z.object({
  total: z.number().int().nonnegative(),
  limit: z.number().int().min(1).max(200),
  offset: z.number().int().nonnegative(),
});
export const ReferenceRunSchema = z
  .object({
    id: UuidSchema,
    run_id: UuidSchema,
    run_name: z.string(),
    run_status: z.string(),
    label: z.string(),
    position: z.number().int().positive(),
    added_at: z.string(),
    added_change_id: UuidSchema,
    removed_at: z.string().nullable(),
    removed_change_id: UuidSchema.nullable(),
    historical: z.boolean(),
  })
  .strict();
export const ReferenceRunPageSchema = PageSchema.extend({
  references: z.array(ReferenceRunSchema),
});
export const CompletionSnapshotSchema = z.object({
  id: UuidSchema,
  experiment_id: UuidSchema,
  record_revision: RevisionSchema,
  context_revision: RevisionSchema,
  conclusion: z.string(),
  change_id: UuidSchema,
  receipt_id: UuidSchema,
  actor: z.string(),
  actor_principal_id: UuidSchema,
  reason: z.string().nullable(),
  digest: z.string(),
  created_at: z.string(),
});
export const CompletionSnapshotPageSchema = PageSchema.extend({
  snapshots: z.array(CompletionSnapshotSchema),
});
const EvidenceRowSchema = z.record(z.string(), z.unknown());
export const ExperimentContextSchema = z
  .object({
    schema_version: z.literal(1),
    catalogue_epoch: RevisionSchema,
    experiment: z
      .object({
        id: UuidSchema,
        name: z.string(),
        record_revision: RevisionSchema,
        context_revision: RevisionSchema,
      })
      .passthrough(),
    design_units: z.array(PlannedUnitSchema.passthrough()),
    conditions: z.array(
      z
        .object({
          id: UuidSchema,
          unit_id: UuidSchema,
          factor_id: UuidSchema,
          factor_version_id: UuidSchema,
          kind: z.enum(['planned', 'recorded']),
          value_numeric: ConditionDecimalSchema.nullable(),
          value_categorical: z.string().nullable(),
        })
        .passthrough()
    ),
    factors: z.array(EvidenceRowSchema),
    factor_versions: z.array(
      z
        .object({
          id: UuidSchema,
          factor_id: UuidSchema,
          name: z.string(),
          version: z.number().int().positive(),
          unit_id: UuidSchema.nullable(),
          dimensionless: z.boolean(),
        })
        .passthrough()
    ),
    catalogue_units: z.array(z.object({ id: UuidSchema, symbol: z.string() }).passthrough()),
    runs: z.array(
      z
        .object({
          id: UuidSchema,
          name: z.string(),
          data_revision: RevisionSchema,
          experiment_id: UuidSchema.nullable(),
        })
        .passthrough()
    ),
  })
  .passthrough();
export const UnavailableResponseManifestSchema = z
  .object({
    schema_version: z.literal(1),
    availability: z.literal('responses_unavailable'),
    responses: z.array(z.never()).length(0),
  })
  .strict();
const IncompleteReasons = [
  'no_response_definitions',
  'unexecuted_units',
  'uncomputed_response',
  'unavailable_response',
  'stale_response',
  'non_value_response',
] as const;
const CompletionIncompleteReasonSchema = z.enum(IncompleteReasons);
const PreparedResponseManifestSchema = z
  .object({
    schema_version: z.literal(2),
    availability: z.literal('prepared'),
    acknowledge_incomplete: z.boolean(),
    incomplete_reasons: z.array(CompletionIncompleteReasonSchema),
    matrix: PreparedStudySchema,
  })
  .strict();
const CompletionResponseManifestSchema = z.discriminatedUnion('schema_version', [
  UnavailableResponseManifestSchema,
  PreparedResponseManifestSchema,
]);
const CompletionScalarPinSchema = z
  .object({
    snapshot_id: UuidSchema,
    response_id: UuidSchema,
    run_id: UuidSchema,
    spec_version_id: UuidSchema,
    analysis_run_id: UuidSchema,
    analysis_result_id: UuidSchema,
    input_manifest_id: UuidSchema,
  })
  .strict();
export const COMPLETION_PIN_PAGE_SIZE = 50;
const CompletionScalarPinPageSchema = PageSchema.extend({
  pins: z.array(CompletionScalarPinSchema),
}).strict();
export const CompletionSnapshotDetailSchema = CompletionSnapshotSchema.extend({
  context: ExperimentContextSchema,
  response_manifest: CompletionResponseManifestSchema,
  scalar_pins: CompletionScalarPinPageSchema,
});
/** The server also repeats the first reason under a `reason` key that this ignores. */
export const CompletionAcknowledgmentDetailSchema = z.object({
  code: z.literal('completion_acknowledgment_required'),
  reasons: z.array(z.enum([...IncompleteReasons, 'responses_unavailable'])).min(1),
});
export const ExperimentDuplicateSchema = z
  .object({
    name: z.string().trim().min(1, 'Enter a name for the follow-up.').max(255),
    experiment_type: ExperimentTypeSchema.nullable(),
    unit_ids: z.array(UuidSchema).min(1).max(500).nullable(),
    sample_role_overrides: z.record(UuidSchema, SampleRoleSchema),
    copy_references: z.boolean(),
    owner_membership_id: UuidSchema.nullable(),
  })
  .strict();
const MoveFields = {
  run_id: UuidSchema,
  expected_home_experiment_id: UuidSchema.nullable(),
  experiment_id: UuidSchema,
  acknowledge_reference_removal: z.boolean(),
};
export const ExecutionMoveSchema = z.union([
  z.object({ ...MoveFields, unit_id: UuidSchema }).strict(),
  z.object({ ...MoveFields, unit: BoundUnitCreateSchema }).strict(),
]);
export const ExecutionMoveBatchSchema = z
  .object({
    reason: ReasonSchema,
    moves: z.array(ExecutionMoveSchema).min(1).max(500),
    expected_revisions: z.record(UuidSchema, RevisionSchema),
  })
  .strict()
  .superRefine((body, context) => {
    const runs = new Set<string>(),
      units = new Set<string>(),
      parents = new Set<string>();
    for (const [index, move] of body.moves.entries()) {
      if (runs.has(move.run_id))
        context.addIssue({
          code: 'custom',
          path: ['moves', index],
          message: 'Choose each run once.',
        });
      runs.add(move.run_id);
      parents.add(move.experiment_id);
      if (move.expected_home_experiment_id) parents.add(move.expected_home_experiment_id);
      if ('unit_id' in move) {
        if (units.has(move.unit_id))
          context.addIssue({
            code: 'custom',
            path: ['moves', index],
            message: 'Choose each destination unit once.',
          });
        units.add(move.unit_id);
      }
    }
    if (
      parents.size !== Object.keys(body.expected_revisions).length ||
      [...parents].some((id) => !Object.hasOwn(body.expected_revisions, id))
    )
      context.addIssue({
        code: 'custom',
        path: ['expected_revisions'],
        message: 'Review every source and destination study before moving runs.',
      });
  });
export const MoveReceiptSchema = ExperimentReceiptSchema.extend({
  operation: z.literal('experiment.runs.move'),
  result: z.object({
    kind: z.literal('experiment_move'),
    id: UuidSchema,
    experiments: z.array(
      z.object({
        id: UuidSchema,
        record_revision: RevisionSchema,
        context_revision: RevisionSchema,
      })
    ),
  }),
});
export const ExperimentExportSchema = z.object({
  schema_version: z.literal(1),
  representation: z.literal('experiment_design'),
  source: z.object({
    kind: z.enum(['current', 'completion_snapshot']),
    experiment_id: UuidSchema,
    record_revision: RevisionSchema,
    context_revision: RevisionSchema,
    completion_snapshot_id: UuidSchema.nullable(),
  }),
  selection: z.object({
    mode: z.enum(['page', 'explicit']),
    unit_ids: z.array(UuidSchema),
    total_units: z.number().int().nonnegative(),
    selected_units: z.number().int().min(0).max(200),
    limit: z.number().int().min(1).max(200),
    offset: z.number().int().nonnegative(),
    has_more: z.boolean(),
    include_retired: z.boolean(),
  }),
  context: ExperimentContextSchema,
  response_manifest: CompletionResponseManifestSchema,
  completion: EvidenceRowSchema.nullable(),
});
export type ExperimentTransition = z.infer<typeof ExperimentTransitionSchema>;
export type TransitionAction = ExperimentTransition['action'];
export type ReferenceRunAdd = z.infer<typeof ReferenceRunAddSchema>;
export type ReferenceRun = z.infer<typeof ReferenceRunSchema>;
export type ReferenceRunPage = z.infer<typeof ReferenceRunPageSchema>;
export type CompletionSnapshot = z.infer<typeof CompletionSnapshotSchema>;
export type CompletionSnapshotDetail = z.infer<typeof CompletionSnapshotDetailSchema>;
export type CompletionAcknowledgmentReason = z.infer<
  typeof CompletionAcknowledgmentDetailSchema
>['reasons'][number];
export type CompletionScalarPin = z.infer<typeof CompletionScalarPinSchema>;
export type CompletionScalarPinPage = z.infer<typeof CompletionScalarPinPageSchema>;
export type ExperimentDuplicate = z.infer<typeof ExperimentDuplicateSchema>;
export type ExecutionMoveBatch = z.infer<typeof ExecutionMoveBatchSchema>;
export type ExperimentActionReceipt =
  | z.infer<typeof ExperimentReceiptSchema>
  | z.infer<typeof MoveReceiptSchema>;
export type ExperimentExport = z.infer<typeof ExperimentExportSchema>;
