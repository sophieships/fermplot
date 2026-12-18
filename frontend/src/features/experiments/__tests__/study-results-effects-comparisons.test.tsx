import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

describe('Effects comparisons', () => {
  it('reports an effect as not detected without claiming equivalence', async () => {
    await renderAt('/', <EffectsView effects={effectsPayload} />);
    const panel = screen.getByRole('region', { name: 'Effects of Titer' });
    const effects = within(panel).getByRole('region', { name: 'Effects for Titer' });
    expect(within(effects).getByRole('row', { name: /^Block/ })).toHaveTextContent('Not detected');
    expect(effects).toHaveTextContent(
      'Equivalence · Not assessed — no equivalence margin declared'
    );
    expect(panel).not.toHaveTextContent(/\bno (difference|effect)\b/i);
  });

  it('shows log-scale effects as ratios', async () => {
    await renderAt('/', <EffectsView effects={effectsPayload} />);
    await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
    const panel = screen.getByRole('region', { name: 'Effects of Titer (log)' });
    const effects = within(panel).getByRole('region', { name: 'Effects for Titer (log)' });
    expect(
      within(effects).getByRole('columnheader', { name: 'Difference (equal at ratio 1)' })
    ).toBeVisible();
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
