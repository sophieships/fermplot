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
  const log = effects.responses[1];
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
  return effects;
}

it('shows the declared margin, TOST interval, and verdict for each target', async () => {
  await renderAt('/', <EffectsView effects={declaredEffects()} />);
  const panel = within(await screen.findByRole('region', { name: 'Effects of Titer' }));
  const comparisons = within(panel.getByRole('region', { name: 'Effects for Titer' }));
  const row = within(comparisons.getByRole('row', { name: /^Temperature/ }));
  expect(row.getByRole('cell', { name: 'Detected' })).toBeVisible();
  expect(row.getByText('37 vs 30 · Equivalent')).toBeVisible();
  expect(row.getByText('30 vs 37 · Not shown equivalent')).toHaveTextContent(
    'Declared after results'
  );
  expect(comparisons.getByRole('row', { name: /^IPTG/ })).toHaveTextContent(
    'Not assessed — no equivalence margin declared'
  );
  const equivalent = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
  expect(equivalent.getByText('90% TOST interval')).toBeVisible();
  expect(equivalent.getByText('-0.1 to 0.48 g/L')).toBeVisible();
  expect(equivalent.getByText('-0.4 to 0.5 g/L')).toBeVisible();
  expect(equivalent.getByText('Equivalent')).toBeVisible();
  const crossed = within(panel.getByText('Temperature 30 vs 37').closest('li')!);
  expect(crossed.getByText('Not shown equivalent')).toBeVisible();
  expect(crossed.getByText('Declared after results')).toBeVisible();
});

it('keeps the declared direction when the best level comes first in the fit', async () => {
  const effects = declaredEffects();
  const fit = effects.responses[0].fit!;
  fit.equivalence = [fit.equivalence[0]];
  fit.best_levels = { Temperature: '30' };
  fit.effects = [
    {
      ...fit.effects.find((effect) => effect.factor === 'Temperature')!,
      level: '30',
      reference: '37',
      estimate: -0.2,
      low: -0.55,
      high: 0.15,
      resolution_threshold: 0.35,
      resolved: false,
      priority: 'primary',
      best_vs_runner_up: true,
    },
  ];
  await renderAt('/', <EffectsView effects={effects} />);
  const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
  const table = within(panel.getByRole('region', { name: 'Effects for Titer' }));
  const row = within(table.getByRole('row', { name: /^Temperature/ }));
  expect(row.getByText('30 °C vs 37 °C')).toBeVisible();
  expect(row.getByRole('cell', { name: '-0.2 g/L' })).toBeVisible();
  expect(row.getByRole('cell', { name: 'Not detected' })).toBeVisible();
  expect(row.getByRole('cell', { name: '37 vs 30 · Equivalent' })).toBeVisible();
  const target = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
  expect(target.getByText('-0.4 to 0.5 g/L')).toBeVisible();
  expect(target.getByText('0.2 g/L')).toBeVisible();
});

it('shows the declared ratio and timing when the control comparison is reversed', async () => {
  const effects = declaredEffects();
  const fit = effects.responses[1].fit!;
  fit.effects = [
    {
      ...fit.effects.find((effect) => effect.factor === 'Temperature')!,
      level: '30',
      reference: '37',
      estimate: 0.9691,
      low: 0.9186,
      high: 1.0224,
      priority: 'primary',
      adjustment: 'pointwise',
    },
  ];
  await renderAt('/', <EffectsView effects={effects} />);
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  const panel = within(screen.getByRole('region', { name: 'Effects of Titer (log)' }));
  const table = within(panel.getByRole('region', { name: 'Effects for Titer (log)' }));
  const row = within(table.getByRole('row', { name: /^Temperature/ }));
  expect(row.getByText('30 °C vs 37 °C')).toBeVisible();
  expect(row.getByRole('cell', { name: '×0.9691' })).toBeVisible();
  expect(row.getByText('37 vs 30 · Not shown equivalent')).toHaveTextContent(
    'Declared after results'
  );
  const target = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
  expect(target.getByText('0.95 to 1.06×')).toBeVisible();
  expect(target.getByText('0.99 to 1.077 ×')).toBeVisible();
});

it('names the TOST interval beside the interval of a comparison', async () => {
  const effects = declaredEffects();
  const log = effects.responses[1].fit!;
  log.equivalence[0].target.ratio_high = 2.76;
  Object.assign(log.equivalence[0].result!, { high: 2.7599999999999993, p_value: 0.049 });
  await renderAt('/', <EffectsView effects={effects} />);
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  const table = within(screen.getByRole('region', { name: 'Effects for Titer (log)' }));
  expect(table.getByRole('columnheader', { name: '95% interval' })).toBeVisible();
  expect(table.getByRole('row', { name: /^Temperature/ })).toHaveTextContent(
    'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.'
  );
});

it('compares like directions across responses and separates missing margins from unavailable contrasts', async () => {
  const effects = declaredEffects();
  const raw = effects.responses[0];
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
