import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import type {
  BalanceMethodsRead,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import {
  balanceOptions,
  delivered,
  glucose,
  glucoseInput,
  opticalDensity,
  storedBalance,
  storedBalanceSpec,
} from './balance-response-fixtures';

export const closureOptions: BalanceMethodsRead = {
  ...balanceOptions,
  entry_roles: [
    { role: 'concentration', quantity_kind: 'concentration' },
    { role: 'optical_density', quantity_kind: 'optical_density' },
    { role: 'delivered', quantity_kind: 'cumulative_amount_delivered' },
    { role: 'removed', quantity_kind: 'cumulative_amount_removed' },
  ],
  methods: [
    ...balanceOptions.methods,
    {
      method: 'closure:v1',
      family: 'closure',
      unit: '1',
      basis: 'mol/mol',
      roles: [
        {
          role: 'sampled_volume',
          quantity_kind: 'cumulative_volume_withdrawn',
          required: false,
          same_species_as: null,
          species: null,
          stands_in_for: null,
        },
      ],
    },
  ],
};

export const carbonRemoved = selectedMetricFixture({
  id: 'aaaaaaaa-1111-4222-8333-444444444447',
  code: 'co2_removed',
  display_name: 'CO₂ removed',
  quantity_kind: 'cumulative_amount_removed',
  species: 'carbon_dioxide',
});
const carbonDelivered = selectedMetricFixture({
  id: 'aaaaaaaa-1111-4222-8333-444444444448',
  code: 'co2_delivered',
  display_name: 'CO₂ delivered',
  quantity_kind: 'cumulative_amount_delivered',
  species: 'carbon_dioxide',
});
const undefinedFormula = selectedMetricFixture({
  id: 'aaaaaaaa-1111-4222-8333-444444444449',
  code: 'unknown_material',
  display_name: 'Unknown material concentration',
  quantity_kind: 'concentration',
  species: 'unknown_material',
});

export const storedClosureSpec: ScientificSpecV2Output = {
  schema_version: 2,
  inputs: {},
  calculation: {
    method: 'closure:v1',
    parameters: { element: 'carbon', max_bracket_gap_hours: 2 },
  },
  selection: storedBalanceSpec.selection,
  species: [
    { inputs: { concentration: glucoseInput } },
    {
      inputs: {
        optical_density: {
          ...glucoseInput,
          metric_id: opticalDensity.id,
          source_kind: 'measurements',
        },
      },
    },
  ],
  gas: {
    form: 'totals',
    carbon_dioxide_release: {
      sign: 'reversed',
      total: {
        ...glucoseInput,
        metric_id: 'aaaaaaaa-1111-4222-8333-444444444450',
        source_kind: 'measurements',
      },
    },
    oxygen_uptake: {
      sign: 'as_named',
      total: {
        ...glucoseInput,
        metric_id: 'aaaaaaaa-1111-4222-8333-444444444451',
        source_kind: 'measurements',
      },
    },
  },
};

export const storedClosure: ResponseDefinition = {
  ...storedBalance,
  label: 'Carbon recovery',
  objective: 'descriptive',
  active_spec: {
    ...storedBalance.active_spec,
    metric_id: null,
    method: 'closure:v1',
    spec: storedClosureSpec,
    output_basis: 'mol/mol',
    output_unit_symbol: '1',
    output_unit_id: null,
    output_dimensionless: true,
    inputs: [
      { input_key: 'species.0.concentration', metric_id: glucose.id },
      { input_key: 'species.1.optical_density', metric_id: opticalDensity.id },
    ],
  },
};

export const closureMetrics = [
  glucose,
  opticalDensity,
  delivered,
  carbonRemoved,
  carbonDelivered,
  undefinedFormula,
];
