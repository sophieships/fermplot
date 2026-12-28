import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { EffectsView } from '../components/results-effects';
import { EffectsTable } from '../components/results-effects-comparisons';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

describe('Effects comparisons', () => {
  it('shows log-scale effects as ratios', async () => {
    await renderAt('/', <EffectsView effects={effectsPayload} />);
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
    await renderAt('/', <EffectsView effects={payload} />);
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
    await renderAt('/', <EffectsView effects={payload} />);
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
    await renderAt('/', <EffectsView effects={payload} />);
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
    await renderAt('/', <EffectsView effects={payload} />);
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
    await renderAt('/', <EffectsView effects={payload} />);
    const table = screen.getByRole('region', { name: 'Effects for Titer' });
    const [, comparison] = within(table).getAllByRole('row');

    expect(within(table).getAllByRole('row')).toHaveLength(2);
    expect(comparison).toHaveTextContent('37 °C vs 30 °C');
    expect(comparison).toHaveTextContent('Best vs runner-up');
    expect(comparison).toHaveTextContent(label);
  });
});
