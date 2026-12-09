import type { Metric, MetricListItem } from '../metrics';
import type { UnitSummary } from '../units';

const timestamp = '2026-06-01T00:00:00Z';

type MetricFixture = Metric & Pick<MetricListItem, 'analysis_role'>;

export function metricFixture(
  code: string,
  displayName: string,
  overrides: Partial<MetricFixture> = {}
): MetricFixture {
  return {
    id: `id-${code}`,
    code,
    display_name: displayName,
    measurement_category: null,
    default_unit_id: null,
    description: null,
    method: null,
    basis: null,
    wavelength: null,
    assay_type: null,
    quantity_kind: null,
    species: null,
    reported_as: null,
    analysis_role: null,
    is_timeseries: true,
    alternative_names: [],
    sub_metrics: [],
    is_active: true,
    is_reviewed: true,
    validation_min: null,
    validation_max: null,
    version: 1,
    created_at: timestamp,
    updated_at: timestamp,
    ...overrides,
  };
}

export function unitFixture(
  fields: Pick<UnitSummary, 'id' | 'symbol' | 'name' | 'unit_type' | 'base_unit_id'>
): UnitSummary {
  return {
    conversion_factor: null,
    conversion_offset: null,
    conversion_factor_exact: null,
    conversion_offset_exact: null,
    created_at: timestamp,
    updated_at: timestamp,
    ...fields,
  };
}
