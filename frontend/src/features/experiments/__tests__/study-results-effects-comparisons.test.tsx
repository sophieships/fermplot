import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { EffectsTable } from '../components/results-effects-comparisons';
import { renderEffects } from './study-results-harness';

describe('Effects comparisons', () => {
  it('shows log-scale effects as ratios', async () => {
    await renderEffects(effectsPayload);
    await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
    const panel = screen.getByRole('region', { name: 'Effects of Titer (log)' });
    const effects = within(panel).getByRole('region', { name: 'Effects for Titer (log)' });
    expect(within(effects).getByRole('columnheader', { name: 'Difference test' })).toBeVisible();
    const temperature = within(within(effects).getByRole('row', { name: /^Temperature/ }));
    expect(temperature.getByRole('cell', { name: '×0.9781 to ×1.089' })).toBeVisible();
    expect(temperature.getByRole('cell', { name: 'Not detected' })).toBeVisible();
    expect(effects).toHaveTextContent(
      'Equivalence · Not assessed — no equivalence margin declared'
    );
    const iptg = within(effects).getByRole('row', { name: /^IPTG/ });
    expect(iptg).toHaveTextContent('0.5 vs 0.1×1.53×1.45 to ×1.614');
    expect(iptg).toHaveTextContent('×1.055×1.078');
    expect(within(iptg).getByRole('cell', { name: 'Detected' })).toBeVisible();
    expect(panel).toHaveTextContent('Log scale');
  });

  it('leads with the Hsu interval and shows its best-level call', async () => {
    const payload = structuredClone(effectsPayload);
    const fit = payload.responses[0].fit!;
    const comparison = fit.effects.find((effect) => effect.factor === 'Temperature')!;
    fit.effects = [
      {
        ...comparison,
        level: '37',
        reference: '33',
        estimate: 0.48,
        low: 0,
        high: 0.897631276,
        detectable_effect: null,
        resolution_threshold: null,
        adjustment: 'hsu',
        priority: 'primary',
        best_call: 'best',
        resolved: true,
      },
    ];
    await renderEffects(payload);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    const [, first] = within(table).getAllByRole('row');

    expect(first).toHaveTextContent('37 °C vs best of others');
    expect(within(first).getByText('Hsu-adjusted (comparisons with the best)')).toBeVisible();
    expect(first).toHaveTextContent('Primary');
    expect(within(first).getByRole('cell', { name: 'The best' })).toBeVisible();
  });

  it('shows the FP-510 best-versus-runner-up contrast first with its adjusted detection call', async () => {
    const payload = structuredClone(effectsPayload);
    const fit = payload.responses[0].fit!;
    const factor = 'Methanol setpoint';
    fit.numeric_factor_units = { [factor]: 'g/L' };
    fit.factors = [factor];
    fit.factor_coding = { [factor]: { kind: 'categorical' } };
    fit.comparison_family = 'by_factor';
    fit.best_levels = { [factor]: '3' };
    fit.effects = [
      {
        factor,
        level: '3',
        reference: '1.5',
        estimate: 0.2,
        low: -0.23,
        high: 0.63,
        detectable_effect: 0.56,
        resolution_threshold: 0.43,
        resolved: false,
        adjustment: 'tukey_kramer',
        priority: 'primary',
        best_vs_runner_up: true,
      },
      {
        factor,
        level: '3',
        reference: '0.5',
        estimate: 0.7,
        low: 0.27,
        high: 1.13,
        detectable_effect: 0.56,
        resolution_threshold: 0.43,
        resolved: true,
        adjustment: 'tukey_kramer',
      },
      {
        factor,
        level: '3',
        reference: '5',
        estimate: 0.9,
        low: 0.47,
        high: 1.33,
        detectable_effect: 0.56,
        resolution_threshold: 0.43,
        resolved: true,
        adjustment: 'tukey_kramer',
      },
    ];
    await renderEffects(payload);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    const [, first] = within(table).getAllByRole('row');

    expect(first).toHaveTextContent('3 g/L vs 1.5 g/L');
    expect(first).toHaveTextContent('Best vs runner-up');
    expect(first).toHaveTextContent('Tukey–Kramer-adjusted');
    expect(within(first).getByRole('cell', { name: 'Not detected' })).toBeVisible();
  });

  it('shows the two passing recipes first and keeps the comparisons with the failed recipe', () => {
    const response = structuredClone(effectsPayload.responses[0]);
    const fit = response.fit!;
    fit.factors = ['Recipe', 'Feed'];
    fit.factor_coding = { Recipe: { kind: 'categorical' }, Feed: { kind: 'categorical' } };
    fit.ranking_limits = {
      Recipe: { verdicts: { A: 'pass', B: 'pass', C: 'fail' }, reason: null },
      Feed: { verdicts: { high: 'unknown', low: 'unknown' }, reason: null },
    };
    const recipe = { ...fit.effects[1], factor: 'Recipe', adjustment: 'tukey_kramer' as const };
    fit.effects = [
      { ...recipe, level: 'B', reference: 'A', best_vs_runner_up: true, priority: 'primary' },
      { ...recipe, level: 'C', reference: 'A' },
      { ...recipe, level: 'B', reference: 'C' },
      {
        ...fit.effects[2],
        factor: 'Feed',
        level: 'high',
        reference: 'low',
        best_vs_runner_up: true,
      },
    ];
    const saved = EffectsEvidenceSchema.parse(response);
    if (!saved.fit || 'kind' in saved.fit) throw new Error('Expected a fitted response');
    render(<EffectsTable fit={saved.fit} label="Titer" />);
    const [, lead, first, second, feed] = screen.getAllByRole('row');
    expect(lead).toHaveTextContent('B vs A');
    expect(lead).toHaveTextContent('Best vs runner-up');
    expect(first).toHaveTextContent('C (fails limit) vs A');
    expect(second).toHaveTextContent('B vs C (fails limit)');
    expect(feed).toHaveTextContent('high (limit verdict unknown) vs low (limit verdict unknown)');
    expect(feed).toHaveTextContent('Best vs runner-up');
  });

  it('explains why no level can lead without hiding the failed comparisons', async () => {
    const payload = structuredClone(effectsPayload);
    const fit = payload.responses[0].fit!;
    fit.ranking_limits = {
      Temperature: { verdicts: { '30': 'fail', '37': 'fail' }, reason: 'all_levels_failed' },
      IPTG: { verdicts: { '0.1': 'fail', '0.5': 'fail' }, reason: 'all_levels_failed' },
    };
    await renderEffects(payload);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    expect(table).toHaveTextContent(
      'Temperature · No best or runner-up. All observed levels fail the response limits.'
    );
    expect(table).toHaveTextContent('37 °C (fails limit) vs 30 °C (fails limit)');
    expect(table).not.toHaveTextContent('Best vs runner-up');
  });

  it('explains when the sole eligible level has no runner-up', () => {
    const fit = structuredClone(effectsPayload.responses[0].fit!);
    fit.ranking_limits = {
      Temperature: { verdicts: { '30': 'fail', '37': 'pass' }, reason: 'one_eligible_level' },
    };
    render(<EffectsTable fit={fit} label="Titer" />);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    expect(table).toHaveTextContent('Temperature · No runner-up. Only one level remains');
    expect(table).toHaveTextContent('37 °C vs 30 °C (fails limit)');
  });

  it('labels the first comparison when the plan puts the declared control first', async () => {
    const payload = structuredClone(effectsPayload);
    const fit = payload.responses[0].fit!;
    const control = fit.effects.find((effect) => effect.factor === 'Temperature')!;
    fit.effects = [
      { ...control, adjustment: 'dunnett', priority: 'primary' },
      {
        ...control,
        reference: '33',
        adjustment: 'tukey_kramer',
        priority: 'secondary',
        best_vs_runner_up: true,
      },
    ];
    await renderEffects(payload);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    const [, first] = within(table).getAllByRole('row');

    expect(first).toHaveTextContent('Dunnett-adjusted');
    expect(first).toHaveTextContent('Primary');
  });

  it.each([
    ['dunnett', 'Dunnett-adjusted'],
    ['pointwise', 'Pointwise'],
  ] as const)('shows one %s row when the runner-up is the control', async (adjustment, label) => {
    const payload = structuredClone(effectsPayload);
    const fit = payload.responses[0].fit!;
    const control = fit.effects.find((effect) => effect.factor === 'Temperature')!;
    fit.effects = [{ ...control, adjustment, priority: 'primary', best_vs_runner_up: true }];
    await renderEffects(payload);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    const [, comparison] = within(table).getAllByRole('row');

    expect(within(table).getAllByRole('row')).toHaveLength(2);
    expect(comparison).toHaveTextContent('37 °C vs 30 °C');
    expect(comparison).toHaveTextContent('Best vs runner-up');
    expect(comparison).toHaveTextContent(label);
  });
});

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
  await renderEffects(declaredEffects());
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
  await renderEffects(effects);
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
  await renderEffects(effects);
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
  await renderEffects(effects);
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
  await renderEffects(effects);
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
