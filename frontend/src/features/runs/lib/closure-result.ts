import { z } from 'zod';
import type { components } from '@/lib/api/generated/openapi';
import { comparisonFormatter } from '@/lib/format-measurement';
import { RetainedBalanceResultSchema } from '@/lib/validation/retained-response-result.schema';

type Schemas = components['schemas'];

const RatioSchema = z.object({
  closure: z.number().nullable(),
  closure_withheld: z.string().nullable(),
});

const EndpointRefusalSchema = z.object({
  reason: z.string(),
  channel: z.string().nullish(),
  species: z.string().nullish(),
}) satisfies z.ZodType<
  Pick<Schemas['ClosureRefusal'], 'reason'> &
    Partial<Pick<Schemas['ClosureRefusal'], 'channel' | 'species'>>
>;

const ClosureEndpointSchema = z.object({
  end_hours: z.number(),
  totals: z.union([RatioSchema, EndpointRefusalSchema]),
}) satisfies z.ZodType<{
  end_hours: Schemas['ClosureEndpoint']['end_hours'];
  totals:
    | Pick<Schemas['RetainedClosureTotals'], 'closure' | 'closure_withheld'>
    | Pick<Schemas['ClosureRefusal'], 'reason'>;
}>;

const DistributionTermsSchema = z.object({
  end_mol: z.number(),
  withdrawn_mol: z.number(),
  removed_mol: z.number(),
}) satisfies z.ZodType<Pick<Schemas['ClosureTerms'], 'end_mol' | 'withdrawn_mol' | 'removed_mol'>>;

const ElementTotalsSchema = RatioSchema.extend({
  in_mol: z.number().positive(),
  oxygen_mol: z.number(),
  unaccounted_mol: z.number(),
}) satisfies z.ZodType<
  Pick<
    Schemas['RetainedClosureTotals'],
    'closure' | 'closure_withheld' | 'in_mol' | 'oxygen_mol' | 'unaccounted_mol'
  >
>;

const ElementSchema = z.enum(['carbon', 'nitrogen', 'electrons']);
const ClosureCalculationSchema = z.object({
  method: z.literal('closure:v1'),
  parameters: z.object({ element: ElementSchema }),
}) satisfies z.ZodType<{
  method: Schemas['ClosureCalculation']['method'];
  parameters: Pick<Schemas['ClosureParameters'], 'element'>;
}>;
const AbsentGasesSchema = z.array(z.enum(['oxygen', 'carbon_dioxide'])) satisfies z.ZodType<
  NonNullable<Schemas['ScientificSpecV2-Output']['absent_gases']>
>;
const SpeciesEntriesSchema = z.object({
  species: z.array(z.object({ inputs: z.record(z.string(), z.object({ metric_id: z.string() })) })),
});

const ElementLedgerSchema = z.object({
  element: ElementSchema,
  terms: z.record(z.string(), DistributionTermsSchema),
  basis: z.record(z.string(), z.enum(['broth', 'liquid'])),
  totals: ElementTotalsSchema,
  through_run: z.array(ClosureEndpointSchema).optional(),
}) satisfies z.ZodType<Pick<Schemas['RetainedElementClosure'], 'element' | 'basis'>>;

const MassLedgerSchema = z.object({
  closure: z.number(),
  unaccounted_g: z.number(),
  start_mass_g: z.number(),
  delivered_g: z.record(z.string(), z.number()),
  calculated_end_mass_g: z.number(),
  measured_end_mass_g: z.number(),
  sampled_g: z.number(),
  removed_g: z.number(),
  net_oxygen_uptake_g: z.number().nullable(),
  net_carbon_dioxide_release_g: z.number().nullable(),
}) satisfies z.ZodType<
  Pick<
    Schemas['RetainedMassClosure'],
    | 'closure'
    | 'unaccounted_g'
    | 'start_mass_g'
    | 'delivered_g'
    | 'calculated_end_mass_g'
    | 'measured_end_mass_g'
    | 'sampled_g'
    | 'removed_g'
    | 'net_oxygen_uptake_g'
    | 'net_carbon_dioxide_release_g'
  >
>;

export type ElementLedger = z.output<typeof ElementLedgerSchema>;
export type MassLedger = z.output<typeof MassLedgerSchema>;
export type ClosureEndpoint = z.output<typeof ClosureEndpointSchema>;

/** A ratio with the figures that keep it on its own side of 1, where everything is accounted for. */
export function formatClosureRatio(ratio: number | null, unit: string): string {
  const againstOne = {
    values: ratio === null ? [] : [ratio],
    compare: (printed: number) => Math.sign(printed - 1),
  };
  return comparisonFormatter([againstOne])(ratio, unit);
}

const StoredClosureResultSchema = z
  .object(RetainedBalanceResultSchema.shape)
  .pick({
    schema_version: true,
    outcome: true,
    value: true,
    basis: true,
    bounds: true,
    reason: true,
    role: true,
    time_hours: true,
    coverage: true,
    missing_terms: true,
    volume_source: true,
    withdrawal_source: true,
    operation_mode: true,
  })
  .extend({
    method: z.enum(['closure:v1', 'mass_closure:v1']),
    unit: z.string(),
  });

export function readClosureResult(
  outputs: Schemas['AnalysisResultRead']['scalar_outputs'],
  parameters: Schemas['AnalysisRunRead']['parameters']
) {
  const result = StoredClosureResultSchema.safeParse(outputs);
  if (!result.success) return;
  const isMass = result.data.method === 'mass_closure:v1';
  const element = isMass ? undefined : ElementLedgerSchema.safeParse(outputs?.closure).data;
  return {
    result: result.data,
    element,
    mass: isMass ? MassLedgerSchema.safeParse(outputs?.mass_closure).data : undefined,
    speciesEntries: SpeciesEntriesSchema.safeParse(parameters).data?.species ?? [],
    elementName:
      element?.element ??
      ClosureCalculationSchema.safeParse(parameters?.calculation).data?.parameters.element,
    oxygenAbsent:
      AbsentGasesSchema.safeParse(parameters?.absent_gases).data?.includes('oxygen') === true,
  };
}
