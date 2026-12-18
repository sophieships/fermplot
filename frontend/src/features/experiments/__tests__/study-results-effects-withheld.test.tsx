import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

it('shows one selected response and its status while filtering or navigating by keyboard', async () => {
  const user = userEvent.setup();
  await renderAt('/', <EffectsView effects={effectsPayload} />);
  const roster = within(screen.getByRole('radiogroup', { name: 'Selected response' }));
  expect(screen.getByRole('heading', { name: 'Responses · 2 of 4 fitted' })).toBeVisible();
  const first = roster.getByRole('radio', { name: 'Titer' });
  expect(first).toBeChecked();
  expect(roster.getByText('Refused · Rank deficient')).toBeVisible();
  expect(roster.getByText('Withheld · Results not current')).toBeVisible();
  first.focus();
  await user.keyboard('{ArrowDown}');
  expect(roster.getByRole('radio', { name: 'Titer (log)' })).toBeChecked();
  expect(screen.getByRole('region', { name: 'Effects of Titer (log)' })).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Effects of Titer' })).toBeNull();

  await user.click(screen.getByRole('radio', { name: 'Unavailable' }));
  expect(roster.getAllByRole('radio')).toHaveLength(2);
  expect(screen.getByRole('region', { name: 'Effects of Acetate' })).toBeVisible();
  await user.click(screen.getByRole('radio', { name: 'Fitted' }));
  expect(roster.getAllByRole('radio')).toHaveLength(2);
  expect(roster.getByRole('radio', { name: 'Titer (log)' })).toBeChecked();
});
