import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

it('shows the split-plot denominator stratum for each term', async () => {
  const payload = structuredClone(effectsPayload);
  const fit = payload.responses[0].fit;
  if (!fit) throw new Error('Expected a fitted response');
  fit.whole_plot_error = { sum_of_squares: 4.5, df: 2 };
  fit.terms = fit.terms
    .filter((term) => term.factors.length > 0)
    .map((term) => ({
      ...term,
      error_stratum:
        term.factors.length === 1 && term.factors[0] === 'Temperature' ? 'whole_plot' : 'sub_plot',
    }));
  await renderAt('/', <EffectsView effects={payload} />);
  const panel = screen.getByRole('region', { name: 'Effects of Titer' });
  const terms = within(panel).getByRole('region', { name: 'Terms for Titer' });
  expect(within(terms).getByRole('columnheader', { name: 'Error stratum' })).toBeVisible();
  expect(
    within(within(terms).getByRole('row', { name: /^Temperature Whole plot / })).getByRole('cell', {
      name: 'Whole plot',
    })
  ).toBeVisible();
  expect(
    within(within(terms).getByRole('row', { name: /^Temperature × IPTG Sub-plot / })).getByRole(
      'cell',
      { name: 'Sub-plot' }
    )
  ).toBeVisible();
  expect(panel).toHaveTextContent('Whole-plot error sum of squares 4.5 on 2 df');
});
