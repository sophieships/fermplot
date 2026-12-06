import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

it('shows the declared margin, TOST interval, and verdict for each target', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  if (!response.fit) throw new Error('Expected a fitted response');
  response.fit.equivalence = [
    {
      target: {
        response_id: response.response_id,
        factor_id: 'temperature',
        level: '37',
        reference_level: '30',
        low: -0.4,
        high: 0.5,
      },
      factor: 'Temperature',
      after_results: false,
      result: {
        interval_level: 0.9,
        estimate: 0.2,
        low: -0.1,
        high: 0.48,
        p_value: 0.044,
        verdict: 'equivalent',
      },
    },
    {
      target: {
        response_id: response.response_id,
        factor_id: 'temperature',
        level: '30',
        reference_level: '37',
        low: -0.2,
        high: 0.3,
      },
      factor: 'Temperature',
      after_results: true,
      result: {
        interval_level: 0.9,
        estimate: -0.2,
        low: -0.48,
        high: 0.1,
        p_value: 0.5,
        verdict: 'not_shown_equivalent',
      },
    },
  ];
  await renderAt('/', <EffectsView effects={effects} />);
  const panel = within(await screen.findByRole('region', { name: 'Effects of Titer' }));
  const equivalent = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
  expect(equivalent.getByText('90% interval')).toBeVisible();
  expect(equivalent.getByText('-0.1 to 0.48 g/L')).toBeVisible();
  expect(equivalent.getByText('-0.4 to 0.5 g/L')).toBeVisible();
  expect(equivalent.getByText('Equivalent')).toBeVisible();
  const crossed = within(panel.getByText('Temperature 30 vs 37').closest('li')!);
  expect(crossed.getByText('Not shown equivalent')).toBeVisible();
  expect(crossed.getByText('Declared after results')).toBeVisible();
});
