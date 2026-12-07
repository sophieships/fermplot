import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import type {
  BalanceMethodsRead,
  BalanceRoleOption,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { delivered, role, storedBalance, storedBalanceSpec } from './balance-response-fixtures';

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

export const scale = metric(10, 'scale', 'Scale', 'vessel_mass');
export const volume = metric(11, 'broth_volume', 'Broth volume', 'volume');
export const density = metric(12, 'broth_density', 'Broth density', 'density');
export const feed = metric(13, 'feed_mass', 'Feed mass', 'cumulative_mass_delivered');
export const base = metric(14, 'base_mass', 'Base mass', 'cumulative_mass_delivered');
export const oxygen = metric(15, 'oxygen', 'Oxygen total', 'cumulative_net_gas_exchange', 'oxygen');
export const carbonDioxide = metric(
  16,
  'carbon',
  'Carbon total',
  'cumulative_net_gas_exchange',
  'carbon_dioxide'
);

export const massOptions: BalanceMethodsRead = {
  entry_roles: [],
  solution_quantity_kind: 'cumulative_mass_delivered',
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
        role('mass_removed', 'cumulative_amount_removed'),
      ],
      volume_sources: [
        {
          volume_source: 'measured',
          roles: [role('volume', 'volume', { required: true })],
          density_role: role('density', 'density', { required: true }),
        },
        {
          volume_source: 'weight_over_density',
          roles: [role('vessel_mass', 'vessel_mass', { required: true })],
          density_role: role('density', 'density', { required: true }),
        },
      ],
    },
  ],
};

export const massMetrics = [scale, volume, density, feed, base, oxygen, carbonDioxide, delivered];
export const massInput = (metricId: string) =>
  ({
    metric_id: metricId,
    source_kind: 'measurements',
    acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
    assay_method: null,
  }) as const;

export const storedMassSpec = {
  schema_version: 2,
  inputs: { vessel_mass: massInput(scale.id) },
  solutions: { Feed: massInput(feed.id), Base: massInput(base.id) },
  selection: storedBalanceSpec.selection,
  calculation: {
    method: 'mass_closure:v1',
    parameters: {
      max_bracket_gap_hours: 2,
      volume_source: 'weight_over_density',
      tare_g: 0,
      density: { constant: 1030, source: 'Lab notebook' },
    },
  },
} satisfies ScientificSpecV2Output;

export const storedMass = {
  ...storedBalance,
  label: 'Mass recovery',
  objective: 'descriptive',
  active_spec: {
    ...storedBalance.active_spec,
    metric_id: null,
    method: 'mass_closure:v1',
    spec: storedMassSpec,
    output_basis: 'g/g',
    output_unit_symbol: '1',
    output_unit_id: null,
    output_dimensionless: true,
    inputs: [
      { input_key: 'vessel_mass', metric_id: scale.id },
      { input_key: 'solutions.Feed', metric_id: feed.id },
      { input_key: 'solutions.Base', metric_id: base.id },
    ],
  },
} satisfies ResponseDefinition;
