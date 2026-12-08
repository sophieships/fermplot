import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

it('shows when a censored response withholds the fit', async () => {
  const effects = structuredClone(effectsPayload);
  effects.responses[0] = {
    ...effects.responses[0],
    outcome: 'withheld',
    fit: null,
    withheld: 'censored_response',
    exclusions: { censored_response: 1 },
  };

  await renderAt('/', <EffectsView effects={effects} />);

  const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
  expect(panel.getByText('Censored response')).toBeVisible();
  expect(panel.getByText('1 censored unit')).toBeVisible();
});
