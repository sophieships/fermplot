import { z } from 'zod';
import type { components } from '@/lib/api/generated/openapi';
import { UuidSchema } from './common.schema';

export const FactorKindSchema = z.enum(['numeric', 'categorical']);
export const SampleRoleSchema = z.enum(['treatment', 'control', 'blank']);
export const DesignRoleSchema = z.enum(['factorial', 'center_point', 'validation', 'unspecified']);
export const ReplicateKindSchema = z.enum(['independent', 'grouped', 'unspecified']);
export const ConditionKindSchema = z.enum(['planned', 'recorded']);
const PositionSchema = z.number().int().min(1).max(2147483647);
const ShortTextSchema = z.string().trim().max(120).nullable();

function isConditionDecimal(value: string): boolean {
  const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(value);
  if (!match || value.length > 80) return false;
  const fraction = match[3] ?? match[4] ?? '';
  const coefficient = `${match[2] ?? ''}${fraction}`.replace(/^0+/, '') || '0';
  const exponent = Number(match[5] ?? 0) - fraction.length;
  const fractionalPlaces = Math.max(-exponent, 0);
  const integerPlaces = Math.max(coefficient.length + exponent, 0);
  return (
    Number.isFinite(exponent) && fractionalPlaces <= 18 && integerPlaces + fractionalPlaces <= 38
  );
}
export const ConditionDecimalSchema = z
  .string()
  .trim()
  .min(1)
  .max(80)
  .refine(
    isConditionDecimal,
    'Use a finite decimal with at most 38 total digits and 18 decimal places.'
  );
export const PlannedUnitSchema = z.object({
  id: UuidSchema,
  current_run_id: UuidSchema.nullable(),
  label: z.string().nullable(),
  position: PositionSchema,
  sample_role: z.union([SampleRoleSchema, z.literal('unclassified')]),
  design_role: DesignRoleSchema,
  replicate_kind: ReplicateKindSchema,
  block_label: z.string().nullable(),
  replicate_group: z.string().nullable(),
  placement: z.string().nullable(),
  note: z.string().nullable(),
  retired_at: z.string().nullable(),
});
const ConditionReadValuesSchema = z
  .looseObject({
    value_numeric: ConditionDecimalSchema.nullable(),
    value_categorical: z.string().nullable(),
  })
  .refine(
    (value) => (value.value_numeric === null) !== (value.value_categorical === null),
    'A condition must have one typed value.'
  );

export const ConditionPageValuesSchema = z.looseObject({
  assignments: z.array(ConditionReadValuesSchema),
});

const RetirementSchema = z.object({ id: UuidSchema, retire: z.literal(true) }).strict();
const FactorUpsertSchema = z
  .object({
    id: UuidSchema.optional(),
    name: z.string().trim().min(1).max(120).optional(),
    kind: FactorKindSchema.optional(),
    position: PositionSchema.optional(),
    unit_id: UuidSchema.nullable().optional(),
    dimensionless: z.boolean().optional(),
    levels: z.array(z.string().trim().min(1).max(120)).min(1).max(100).nullable().optional(),
  })
  .strict()
  .superRefine((value, context) => {
    if (!value.id)
      for (const field of ['name', 'kind', 'position'] as const)
        if (value[field] === undefined)
          context.addIssue({
            code: 'custom',
            path: [field],
            message: 'Required for a new factor.',
          });
    if (value.levels && new Set(value.levels).size !== value.levels.length)
      context.addIssue({ code: 'custom', path: ['levels'], message: 'Levels must be unique.' });
  });
export const FactorBatchSchema = z
  .object({
    factors: z
      .array(z.union([RetirementSchema, FactorUpsertSchema]))
      .min(1)
      .max(20),
  })
  .strict();
const UnitUpsertSchema = z
  .object({
    id: UuidSchema.optional(),
    label: ShortTextSchema.optional(),
    position: PositionSchema.optional(),
    sample_role: SampleRoleSchema.optional(),
    design_role: DesignRoleSchema.optional(),
    replicate_kind: ReplicateKindSchema.optional(),
    block_label: ShortTextSchema.optional(),
    replicate_group: ShortTextSchema.optional(),
    placement: ShortTextSchema.optional(),
    note: z.string().trim().max(10000).nullable().optional(),
  })
  .strict()
  .superRefine((value, context) => {
    if (!value.id)
      for (const field of ['position', 'sample_role'] as const)
        if (value[field] === undefined)
          context.addIssue({ code: 'custom', path: [field], message: 'Required for a new unit.' });
  });
export const UnitBatchSchema = z
  .object({
    units: z
      .array(z.union([RetirementSchema, UnitUpsertSchema]))
      .min(1)
      .max(500),
  })
  .strict();
const ConditionValueSchema = z
  .object({
    unit_id: UuidSchema,
    factor_id: UuidSchema,
    kind: ConditionKindSchema,
    value_numeric: ConditionDecimalSchema.optional(),
    value_categorical: z.string().trim().min(1).max(120).optional(),
    provenance: z.string().trim().min(1).max(2000).optional(),
    reason: z.string().trim().min(1).max(2000).optional(),
  })
  .strict()
  .superRefine((value, context) => {
    if ((value.value_numeric === undefined) === (value.value_categorical === undefined))
      context.addIssue({ code: 'custom', message: 'Supply one numeric or categorical value.' });
    if (value.kind === 'recorded' && !value.provenance)
      context.addIssue({
        code: 'custom',
        path: ['provenance'],
        message: 'Recorded values require provenance.',
      });
    if (value.kind === 'planned' && (value.provenance || value.reason))
      context.addIssue({
        code: 'custom',
        message: 'Planned values do not have recorded provenance or correction reasons.',
      });
  });
const ConditionClearSchema = z
  .object({
    unit_id: UuidSchema,
    factor_id: UuidSchema,
    kind: ConditionKindSchema,
    clear: z.literal(true),
    reason: z.string().trim().min(1).max(2000).optional(),
  })
  .strict()
  .superRefine((value, context) => {
    if (value.kind === 'recorded' && !value.reason)
      context.addIssue({
        code: 'custom',
        path: ['reason'],
        message: 'Clearing a recorded value requires a reason.',
      });
  });
export const ConditionBatchSchema = z
  .object({
    assignments: z
      .array(z.union([ConditionClearSchema, ConditionValueSchema]))
      .min(1)
      .max(10000),
  })
  .strict();
export type Factor = components['schemas']['FactorRead'];
export type FactorVersion = components['schemas']['FactorVersionRead'];
export type PlannedUnit = components['schemas']['PlannedUnitRead'];
export type Condition = components['schemas']['ConditionRead'];
export type FactorPage = components['schemas']['FactorListResponse'];
export type PlannedUnitPage = components['schemas']['UnitListResponse'];
export type ConditionPage = components['schemas']['ConditionListResponse'];
export type DesignCatalogUnit = Pick<
  components['schemas']['UnitResponse'],
  'id' | 'name' | 'symbol' | 'unit_type' | 'base_unit_id'
>;
export type FactorBatch = z.infer<typeof FactorBatchSchema>;
export type UnitBatch = z.infer<typeof UnitBatchSchema>;
export type ConditionBatch = z.infer<typeof ConditionBatchSchema>;
export type DesignBatch = FactorBatch | UnitBatch | ConditionBatch;
export type ConditionKind = z.infer<typeof ConditionKindSchema>;
