import type { GrowthSuggestion, GrowthSuggestionCandidate } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';

export const SUGGESTION_RUN_ID = '123e4567-e89b-42d3-a456-426614174000';
export const DCW_METRIC = {
  id: '123e4567-e89b-42d3-a456-426614174010',
  code: 'dcw',
  name: 'Dry Cell Weight',
};
export const VCD_METRIC = {
  id: '123e4567-e89b-42d3-a456-426614174011',
  code: 'vcd',
  name: 'Viable Cell Density',
};

export function fixtureSuggestionAcquisition(
  id: string,
  channelLabel: string | null = null
): NonNullable<GrowthSuggestion['acquisition']> {
  return {
    ...fixtureDescriptor(SUGGESTION_RUN_ID).acquisition,
    id,
    channel_label: channelLabel,
  };
}

export function fixtureSuggestionCandidate(
  metric: GrowthSuggestion['metric'] & object,
  acquisition: GrowthSuggestion['acquisition'] = null
): GrowthSuggestionCandidate {
  return { metric, acquisition, unit: acquisition ? 'g/L' : null };
}

/** An answer with no series chosen; each outcome overrides what it sets. */
export function fixtureGrowthSuggestion(
  overrides: Partial<GrowthSuggestion> = {}
): GrowthSuggestion {
  return {
    run_id: SUGGESTION_RUN_ID,
    data_revision: '3',
    quality: ['good'],
    evaluator_version: 1,
    outcome: 'no_biomass_metric',
    metric: null,
    acquisition: null,
    unit: null,
    candidates: [],
    window: null,
    rate: null,
    accounting: null,
    search_nonpositive_excluded: null,
    ...overrides,
  };
}

export function fixtureSuggestedGrowth(
  overrides: Partial<GrowthSuggestion> = {}
): GrowthSuggestion {
  return fixtureGrowthSuggestion({
    outcome: 'suggested',
    metric: DCW_METRIC,
    acquisition: fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174020'),
    unit: 'g/L',
    window: { start_hours: 2, end_hours: 6.5 },
    rate: {
      value: 0.416666,
      unit: '1/h',
      doubling_time_hours: 1.663553,
      r_squared: 0.998765,
      n: 6,
      standard_error: 0.004,
      outcome: 'value',
      reason: null,
    },
    accounting: {
      quality_excluded: 1,
      missing_value: 0,
      untimed: 0,
      outside_window: 5,
      non_finite: 0,
      included: 6,
      nonpositive: 0,
    },
    search_nonpositive_excluded: 0,
    ...overrides,
  });
}
