import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

function declaredEffects() {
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
  return effects;
}

it('shows the declared margin, TOST interval, and verdict for each target', async () => {
  await renderAt('/', <EffectsView effects={declaredEffects()} />);
  const panel = within(await screen.findByRole('region', { name: 'Effects of Titer' }));
  const comparisons = within(panel.getByRole('region', { name: 'Effects for Titer' }));
  expect(comparisons.getByRole('row', { name: /^Temperature/ })).toHaveTextContent(
    'DetectedEquivalent'
  );
  expect(comparisons.getByRole('row', { name: /^IPTG/ })).toHaveTextContent(
    'Not assessed — no equivalence margin declared'
  );
  const equivalent = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
  expect(equivalent.getByText('90% interval')).toBeVisible();
  expect(equivalent.getByText('-0.1 to 0.48 g/L')).toBeVisible();
  expect(equivalent.getByText('-0.4 to 0.5 g/L')).toBeVisible();
  expect(equivalent.getByText('Equivalent')).toBeVisible();
  const crossed = within(panel.getByText('Temperature 30 vs 37').closest('li')!);
  expect(crossed.getByText('Not shown equivalent')).toBeVisible();
  expect(crossed.getByText('Declared after results')).toBeVisible();
});

it('compares like directions across responses and separates missing margins from unavailable contrasts', async () => {
  const effects = declaredEffects();
  const [raw, log] = effects.responses;
  log.fit!.equivalence = [
    {
      target: {
        response_id: log.response_id,
        factor_id: 'temperature',
        level: '37',
        reference_level: '30',
        ratio_low: 0.95,
        ratio_high: 1.06,
      },
      factor: 'Temperature',
      after_results: true,
      result: {
        interval_level: 0.9,
        estimate: 1.032,
        low: 0.99,
        high: 1.077,
        p_value: 0.16,
        verdict: 'not_shown_equivalent',
      },
    },
  ];
  raw.fit!.equivalence[1].result = null;
  const user = userEvent.setup();
  await renderAt('/', <EffectsView effects={effects} />);
  const card = within(screen.getByRole('region', { name: 'Equivalence across responses' }));
  const rawRow = card.getByRole('row', { name: /^Titer Difference/ });
  expect(rawRow).toHaveTextContent('-0.4 to 0.5 g/L');
  expect(rawRow).toHaveTextContent('90% · -0.1 to 0.48 g/L');
  expect(rawRow).toHaveTextContent('EquivalentDeclared before results');
  const ratioRow = card.getByRole('row', { name: /^Titer \(log\) Ratio/ });
  expect(ratioRow).toHaveTextContent('0.95 to 1.06×');
  expect(ratioRow).toHaveTextContent('90% · 0.99 to 1.077 ×');
  expect(ratioRow).toHaveTextContent('Not shown equivalentDeclared after results');
  expect(card.getByRole('row', { name: /^Acetate/ })).toHaveTextContent('Unavailable · Refused');
  expect(card.getByRole('row', { name: /^Biomass/ })).toHaveTextContent('Unavailable · Withheld');

  await user.selectOptions(
    screen.getByRole('combobox', { name: 'Equivalence comparison' }),
    'Temperature 30 vs 37'
  );
  expect(rawRow).toHaveTextContent('Contrast unavailable in this fit');
  expect(ratioRow).toHaveTextContent('Not assessed — no equivalence margin declared');
});
