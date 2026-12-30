import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import type {
  BalanceMethodsRead,
  BalanceRoleOption,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import { delivered, role, storedBalanceSpec } from './balance-response-fixtures';

function metric(
  last: number,
  code: string,
  display_name: string,
  quantity_kind: BalanceRoleOption['quantity_kind'],
  species: string | null = null
) {
  return selectedMetricFixture({
    id: `aaaaaaaa-1111-4222-8333-4444444445${last}`,
    code,
    display_name,
    quantity_kind,
    species,
  });
}

const oxygen = metric(15, 'oxygen', 'Oxygen total', 'cumulative_net_gas_exchange', 'oxygen');
const carbonDioxide = metric(
  16,
  'carbon',
  'Carbon total',
  'cumulative_net_gas_exchange',
  'carbon_dioxide'
);

export const massOptions: BalanceMethodsRead = {
  entry_roles: [],
  methods: [
    {
      method: 'mass_closure:v1',
      family: 'mass_closure',
      unit: '1',
      basis: 'g/g',
      roles: [
        role('oxygen_uptake', 'cumulative_net_gas_exchange', { species: 'oxygen' }),
        role('carbon_dioxide_release', 'cumulative_net_gas_exchange', {
          species: 'carbon_dioxide',
        }),
        role('sampled_volume', 'cumulative_volume_withdrawn'),
      ],
    },
  ],
};

export const massMetrics = [oxygen, carbonDioxide, delivered];
export const storedMassSpec = {
  schema_version: 2,
  inputs: {},
  selection: storedBalanceSpec.selection,
  calculation: {
    method: 'mass_closure:v1',
    parameters: { max_bracket_gap_hours: 2 },
  },
} satisfies ScientificSpecV2Output;
