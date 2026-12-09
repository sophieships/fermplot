import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';

export const METHOD_LABELS: Record<ResponseDefinition['active_spec']['method'], string> = {
  'min:v1': 'Minimum',
  'max:v1': 'Maximum',
  'sample_mean:v1': 'Mean of observations',
  'last:v1': 'Last observation',
  'event_value:v1': 'Value at an event',
  'rate:v1': 'Rate',
  'net_formation:v1': 'Net formation',
  'volumetric_productivity:v1': 'Volumetric productivity',
  'yield:v1': 'Yield',
  'growth_rate_on_amounts:v1': 'Growth rate on amounts',
  'specific_rate:v1': 'Specific rate',
  'mean_specific_rate:v1': 'Mean specific rate',
  'viable_cell_integrals:v1': 'Viable cell integrals',
  'closure:v1': 'Element closure',
  'mass_closure:v1': 'Mass closure',
};
