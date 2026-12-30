import { responseDefinition, selectedMetricFixture } from '@/__tests__/fixtures/response';
import type {
  BalanceMethodsRead,
  BalanceRoleOption,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import { ids } from './study-results-fixtures';

export const role = (
  role: BalanceRoleOption['role'],
  quantity_kind: BalanceRoleOption['quantity_kind'],
  options: Partial<BalanceRoleOption> = {}
): BalanceRoleOption => ({
  role,
  quantity_kind,
  required: false,
  same_species_as: null,
  species: null,
  stands_in_for: null,
  ...options,
});
const concentration = role('concentration', 'concentration', { required: true });
const sampledVolume = role('sampled_volume', 'cumulative_volume_withdrawn');

export const balanceOptions: BalanceMethodsRead = {
  entry_roles: [],
  methods: [
    {
      method: 'net_formation:v1',
      family: 'amount',
      unit: 'g',
      basis: null,
      roles: [
        concentration,
        role('delivered', 'cumulative_amount_delivered', { same_species_as: 'concentration' }),
        sampledVolume,
      ],
    },
    {
      method: 'volumetric_productivity:v1',
      family: 'productivity',
      unit: 'g/(L·h)',
      basis: null,
      roles: [concentration, sampledVolume],
    },
    {
      method: 'yield:v1',
      family: 'amount',
      unit: '1',
      basis: 'g/g',
      roles: [
        role('consumed_concentration', 'concentration', { required: true }),
        role('consumed_delivered', 'cumulative_amount_delivered', {
          same_species_as: 'consumed_concentration',
        }),
        role('formed_concentration', 'concentration', { required: true }),
        role('formed_delivered', 'cumulative_amount_delivered', {
          same_species_as: 'formed_concentration',
        }),
        role('formed_optical_density', 'optical_density', {
          same_species_as: 'formed_concentration',
          stands_in_for: 'formed_concentration',
        }),
        sampledVolume,
      ],
    },
    {
      method: 'growth_rate_on_amounts:v1',
      family: 'amount',
      unit: '1/h',
      basis: null,
      roles: [concentration, sampledVolume],
    },
    {
      method: 'specific_rate:v1',
      family: 'specific_rate',
      unit: 'g/(g·h)',
      basis: null,
      roles: [
        role('species', 'concentration', { required: true }),
        role('biomass', 'concentration', { required: true }),
      ],
    },
  ],
};

export const glucose = selectedMetricFixture({
  id: ids.metric,
  code: 'glucose',
  display_name: 'Glucose',
  quantity_kind: 'concentration',
  species: 'glucose',
  measurement_category: 'offline_assay',
  is_timeseries: false,
});
export const delivered = selectedMetricFixture({
  id: 'aaaaaaaa-1111-4222-8333-444444444445',
  code: 'glucose_delivered',
  display_name: 'Glucose feed',
  quantity_kind: 'cumulative_amount_delivered',
  species: 'glucose',
});
export const opticalDensity = selectedMetricFixture({
  id: 'aaaaaaaa-1111-4222-8333-444444444446',
  code: 'od600',
  display_name: 'OD600',
  quantity_kind: 'optical_density',
  species: 'biomass',
});

export const glucoseInput = {
  metric_id: glucose.id,
  source_kind: 'assay_results',
  acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
  assay_method: null,
} as const;

export const storedBalanceSpec: ScientificSpecV2Output = {
  schema_version: 2,
  inputs: { concentration: glucoseInput },
  selection: {
    window: { kind: 'all' },
    quality: ['good'],
    missing_policy: 'no_result_with_reason',
  },
  calculation: { method: 'net_formation:v1', parameters: { max_bracket_gap_hours: 2 } },
};

export const storedBalance = responseDefinition({
  label: 'Glucose formed',
  active_spec: {
    id: ids.specVersion,
    version: 1,
    spec: storedBalanceSpec,
    choices: [],
    spec_digest: 'a'.repeat(64),
    method: 'net_formation:v1',
    inputs: [{ input_key: 'concentration', metric_id: glucose.id }],
    output_unit_id: ids.unit,
    output_dimensionless: false,
    output_unit_symbol: 'g',
    output_basis: null,
    created_at: '2026-09-05T00:00:00Z',
  },
});
