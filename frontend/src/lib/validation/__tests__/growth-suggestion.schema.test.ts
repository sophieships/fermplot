import { describe, expect, it } from 'vitest';
import { GrowthSuggestionSchema } from '../growth-suggestion.schema';
import {
  DCW_METRIC,
  fixtureGrowthSuggestion,
  fixtureSuggestedGrowth,
  fixtureSuggestionAcquisition,
  fixtureSuggestionCandidate,
  VCD_METRIC,
} from './growth-suggestion-fixtures';

describe('growth suggestion schema', () => {
  it('keeps the window, rate and accounting of a suggestion', () => {
    const parsed = GrowthSuggestionSchema.parse(fixtureSuggestedGrowth());

    expect(parsed.window).toEqual({ start_hours: 2, end_hours: 6.5 });
    expect(parsed.rate?.value).toBe(0.416666);
    expect(parsed.accounting?.included).toBe(6);
  });

  it.each([
    ['no biomass metric', fixtureGrowthSuggestion()],
    ['no window', fixtureGrowthSuggestion({ outcome: 'no_window', metric: DCW_METRIC })],
    [
      'a metric choice',
      fixtureGrowthSuggestion({
        outcome: 'metric_choice_required',
        candidates: [fixtureSuggestionCandidate(DCW_METRIC), fixtureSuggestionCandidate(VCD_METRIC)],
      }),
    ],
    [
      'a series choice',
      fixtureGrowthSuggestion({
        outcome: 'series_choice_required',
        metric: DCW_METRIC,
        candidates: [
          fixtureSuggestionCandidate(
            DCW_METRIC,
            fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174021')
          ),
          fixtureSuggestionCandidate(
            DCW_METRIC,
            fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174022')
          ),
        ],
      }),
    ],
  ])('accepts an answer of %s', (_name, body) => {
    expect(GrowthSuggestionSchema.safeParse(body).success).toBe(true);
  });

  it('accepts a window the evaluator refused, with the reason and no value', () => {
    const body = fixtureSuggestedGrowth();
    const parsed = GrowthSuggestionSchema.parse({
      ...body,
      rate: { ...body.rate, value: null, outcome: 'missing', reason: 'insufficient_points' },
    });

    expect(parsed.rate).toMatchObject({ value: null, reason: 'insufficient_points' });
  });

  it('rejects a suggestion without its window', () => {
    expect(GrowthSuggestionSchema.safeParse(fixtureSuggestedGrowth({ window: null })).success).toBe(
      false
    );
  });

  it('rejects a field the contract does not name', () => {
    const result = GrowthSuggestionSchema.safeParse({ ...fixtureSuggestedGrowth(), stored: true });

    expect(result.success).toBe(false);
  });

  it('rejects a quality the suggestion never reads', () => {
    const result = GrowthSuggestionSchema.safeParse({
      ...fixtureSuggestedGrowth(),
      quality: ['good', 'bad'],
    });

    expect(result.success).toBe(false);
  });
});
