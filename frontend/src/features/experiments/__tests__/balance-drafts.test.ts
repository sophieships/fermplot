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
import {
  density,
  massInput,
  massOptions,
  storedMassSpec,
  volume,
} from './mass-closure-response-fixtures';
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
  {
    ...storedMassSpec,
    inputs: { volume: massInput(volume.id), density: massInput(density.id) },
    calculation: {
      method: 'mass_closure:v1',
      parameters: {
        max_bracket_gap_hours: 2,
        volume_source: 'measured',
        volume_reading: 'ungassed_volume',
      },
    },
    absent_gases: ['carbon_dioxide', 'oxygen'],
  },
  {
    ...storedMassSpec,
    calculation: {
      method: 'mass_closure:v1',
      parameters: {
        max_bracket_gap_hours: 2,
        volume_source: 'weight_over_density',
        tare_g: 15,
        density: { g_per_l: 1030, window: { kind: 'interval', start_hours: 1, end_hours: 12 } },
      },
    },
  },
] satisfies ScientificSpecV2Output[])(
  'round-trips mass closure declarations and solution order',
  (stored) => {
    const built = buildBalanceSpec(balanceDraft(stored), massOptions.methods);
    if (!built.ok) throw new Error(built.errors.join(' '));
    expect(sameBalanceSpec(stored, built.spec)).toBe(true);
    expect(Object.keys(built.spec.solutions ?? {})).toEqual(['Feed', 'Base']);
  }
);

it('sends a solution name without its surrounding spaces', () => {
  const draft = balanceDraft(storedMassSpec);
  const massClosure = draft.massClosure;
  if (!massClosure) throw new Error('expected a mass closure draft');
  const padded = massClosure.solutions.map((row, index) =>
    index === 0 ? { ...row, name: ` ${row.name} ` } : row
  );
  const built = buildBalanceSpec(
    { ...draft, massClosure: { ...massClosure, solutions: padded } },
    massOptions.methods
  );
  if (!built.ok) throw new Error(built.errors.join(' '));
  expect(Object.keys(built.spec.solutions ?? {})).toEqual(['Feed', 'Base']);
});
