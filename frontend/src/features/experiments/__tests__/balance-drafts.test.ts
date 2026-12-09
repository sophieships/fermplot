import { expect, it } from 'vitest';
import type { ScientificSpecV2Output } from '@/lib/api/endpoints/balance-methods';
import { sortedJson } from '@/lib/sorted-json';
import { balanceDraft, buildBalanceSpec, sameBalanceSpec } from '../lib/balance-drafts';
import {
  balanceOptions,
  delivered,
  glucoseInput,
  opticalDensity,
  storedBalanceSpec,
} from './balance-response-fixtures';
import { carbonRemoved, closureOptions, storedClosureSpec } from './closure-response-fixtures';
import { massOptions, storedMassSpec } from './mass-closure-response-fixtures';
import { ids } from './study-results-fixtures';

const explicitInput = {
  ...glucoseInput,
  assay_method: 'HPLC',
  acquisition_selection: {
    policy: 'explicit_per_run:v1' as const,
    bindings: [
      { run_id: ids.run, acquisition_id: ids.reference },
      { run_id: ids.secondRun, acquisition_id: ids.referenceEntry },
    ],
  },
};

const storedSpecs: ScientificSpecV2Output[] = [
  {
    ...storedBalanceSpec,
    inputs: {
      concentration: explicitInput,
      delivered: { ...glucoseInput, metric_id: delivered.id, source_kind: 'measurements' },
    },
    selection: {
      ...storedBalanceSpec.selection,
      quality: ['good', 'suspect'],
      window: {
        kind: 'phase',
        phase: {
          policy: 'explicit_per_run:v1',
          bindings: [{ run_id: ids.run, phase_id: ids.reference }],
        },
      },
    },
  },
  {
    ...storedBalanceSpec,
    calculation: { method: 'yield:v1', parameters: { max_bracket_gap_hours: 0 } },
    inputs: {
      consumed_concentration: explicitInput,
      formed_optical_density: {
        ...glucoseInput,
        metric_id: opticalDensity.id,
        source_kind: 'measurements',
      },
    },
  },
  {
    ...storedBalanceSpec,
    calculation: {
      method: 'growth_rate_on_amounts:v1',
      parameters: { max_bracket_gap_hours: 0.25 },
    },
    selection: {
      ...storedBalanceSpec.selection,
      window: {
        kind: 'event_span',
        start: { policy: 'unique_event_kind:v1', event_kind: 'inoculation' },
        end: {
          policy: 'explicit_per_run:v1',
          bindings: [{ run_id: ids.run, event_id: ids.reference, event_kind: 'final_harvest' }],
        },
      },
    },
  },
  {
    ...storedBalanceSpec,
    calculation: {
      method: 'specific_rate:v1',
      parameters: { max_bracket_gap_hours: 24, direction: 'consumption' },
    },
    inputs: { species: glucoseInput, biomass: { ...glucoseInput, metric_id: ids.reference } },
  },
];

it.each(storedSpecs)('round-trips the stored $calculation.method specification', (stored) => {
  const built = buildBalanceSpec(balanceDraft(stored), balanceOptions.methods);
  expect(built.ok).toBe(true);
  if (!built.ok) throw new Error(built.errors.join(' '));
  expect(sortedJson(built.spec)).toEqual(sortedJson(stored));
  expect(sameBalanceSpec(stored, built.spec)).toBe(true);
});

it.each([
  storedClosureSpec,
  {
    schema_version: 2,
    inputs: {},
    calculation: storedClosureSpec.calculation,
    selection: storedClosureSpec.selection,
    absent_gases: ['oxygen'],
    species: [
      { sort: 'flow_only', inputs: { removed: { ...explicitInput, metric_id: carbonRemoved.id } } },
      { inputs: { concentration: explicitInput } },
    ],
  } satisfies ScientificSpecV2Output,
])('round-trips the closure entry order and gas declarations', (stored) => {
  const built = buildBalanceSpec(balanceDraft(stored), closureOptions.methods);
  if (!built.ok) throw new Error(built.errors.join(' '));
  expect(sameBalanceSpec(stored, built.spec)).toBe(true);
});

it.each([
  { ...storedMassSpec, gas: storedClosureSpec.gas },
  { ...storedMassSpec, absent_gases: ['carbon_dioxide', 'oxygen'] },
] satisfies ScientificSpecV2Output[])('round-trips mass closure gas declarations', (stored) => {
  const built = buildBalanceSpec(balanceDraft(stored), massOptions.methods);
  if (!built.ok) throw new Error(built.errors.join(' '));
  expect(sameBalanceSpec(stored, built.spec)).toBe(true);
});

it('authors a production phase with its selected start and the final harvest', () => {
  const stored = {
    ...storedBalanceSpec,
    calculation: {
      method: 'volumetric_productivity:v1',
      product_matrix: 'supernatant',
      parameters: { max_bracket_gap_hours: 8, variant: 'production_phase' },
    },
    selection: {
      ...storedBalanceSpec.selection,
      window: {
        kind: 'event_span',
        start: { policy: 'unique_event_kind:v1', event_kind: 'induction' },
        end: { policy: 'unique_event_kind:v1', event_kind: 'final_harvest' },
      },
    },
  } satisfies ScientificSpecV2Output;
  const built = buildBalanceSpec(balanceDraft(stored), balanceOptions.methods);
  expect(built).toEqual({ ok: true, spec: stored });
});
