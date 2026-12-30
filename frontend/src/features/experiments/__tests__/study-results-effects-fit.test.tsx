import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { renderEffects } from './study-results-harness';

function fittedResponse(index = 0) {
  const effects = structuredClone(effectsPayload);
  const fit = effects.responses[index].fit;
  if (!fit) throw new Error('Expected a fitted response');
  return { effects, fit };
}

describe('Effects fit checks', () => {
  it('shows collinearity warning naming collinear factors', async () => {
    const { effects, fit } = fittedResponse();
    fit.warnings = ['collinear_design'];
    fit.collinear_factors = ['Temperature', 'IPTG'];
    const response = EffectsEvidenceSchema.parse(effects.responses[0]);
    if (!response.fit || 'kind' in response.fit) throw new Error('Expected a fitted response');
    effects.responses[0].fit = response.fit;
    await renderEffects(effects);
    const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
    expect(
      panel.getByText('Collinear design (Temperature, IPTG). Standard errors may be inflated.')
    ).toBeVisible();
  });

  it('shows withheld tests and intervals when there is no measurable residual variation', async () => {
    const { effects, fit } = fittedResponse();
    fit.residual_sd = 0;
    fit.residual_sum_of_squares = 0;
    fit.warnings = ['no_measurable_residual_variation'];
    fit.terms = fit.terms.map((term) => ({
      ...term,
      f_statistic: null,
      p_value: null,
      resolved: null,
    }));
    fit.effects = fit.effects.map((effect) => ({
      ...effect,
      low: null,
      high: null,
      resolution_threshold: null,
      detectable_effect: null,
      resolved: null,
    }));
    fit.cells = fit.cells.map((cell) => ({ ...cell, low: null, high: null }));
    fit.outlier_test = { kind: 'unavailable', reason: 'zero_residual_sum_of_squares' };
    const response = EffectsEvidenceSchema.parse(effects.responses[0]);
    if (!response.fit || 'kind' in response.fit) throw new Error('Expected a fitted response');
    effects.responses[0].fit = response.fit;
    await renderEffects(effects);
    const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
    expect(
      panel.getByText(/No measurable residual variation\. Hypothesis tests and intervals/)
    ).toBeVisible();
    expect(
      panel.getByText(/Outlier test unavailable: no measurable residual variation/)
    ).toBeVisible();
    const terms = within(panel.getByRole('region', { name: 'Terms for Titer' }));
    expect(terms.getAllByText('Withheld').length).toBeGreaterThan(0);
    expect(terms.getByRole('row', { name: /^Block — / })).toBeVisible();
    expect(panel.getByText('Lack of fit').parentElement).toHaveTextContent(
      'No lack-of-fit degrees of freedom'
    );
  });

  it('shows pure error, both F tests, and both fit warnings', async () => {
    const { effects, fit } = fittedResponse();
    fit.fit_checks = {
      pure_error: { sum_of_squares: 0.02, df: 3, f_statistic: null, p_value: null, reason: null },
      lack_of_fit: { sum_of_squares: 0.9, df: 2, f_statistic: 67.5, p_value: 0.0032, reason: null },
      curvature: { sum_of_squares: 0.8, df: 1, f_statistic: 120, p_value: 0.0016, reason: null },
    };
    fit.warnings = ['lack_of_fit_resolved', 'curvature_resolved'];
    await renderEffects(effects);
    const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));

    expect(panel.getByRole('heading', { name: 'Fit checks' })).toBeVisible();
    expect(panel.getByText('Pure error').parentElement).toHaveTextContent('SS 0.02 · 3 df');
    const lackOfFit = panel.getByText('Lack of fit').parentElement;
    expect(lackOfFit).toHaveTextContent('SS 0.9 · 2 df');
    expect(lackOfFit).toHaveTextContent('F(2, 3) 67.5 · p 0.0032');
    const curvature = panel.getByText('Curvature').parentElement;
    expect(curvature).toHaveTextContent('SS 0.8 · 1 df');
    expect(curvature).toHaveTextContent('F(1, 3) 120 · p 0.0016');
    expect(panel.getByText(/Lack of fit detected/)).toBeVisible();
    expect(panel.getByText(/Curvature detected/)).toBeVisible();
  });

  it.each([
    [1.00003, 1, 1.00003, '1.00003 g/L (1.00003 times the residual SD)', '1 on 11 df'],
    [0.4123456, 0.2345208, 1.758247, '0.4123 g/L (1.758 times the residual SD)', '0.2345 on 11 df'],
  ])(
    'prints a block difference of %s above a residual SD of %s',
    async (difference, sd, multiple, spread, residual) => {
      const { effects, fit } = fittedResponse();
      fit.warnings = ['blocks_differ'];
      fit.residual_sd = sd;
      fit.blocks_differ = { difference, ratio: null, residual_sd_multiple: multiple };
      await renderEffects(effects);
      expect(screen.getByText(/^Blocks differ/)).toHaveTextContent(`Blocks differ by ${spread}`);
      expect(screen.getByText(/^Residual standard deviation/)).toHaveTextContent(
        `Residual standard deviation ${residual}`
      );
    }
  );

  it.each([[1, null, 'a factor that rounds to 1 (residual SD is zero)']])(
    'explains a block ratio of %s that is %s residual SDs',
    async (ratio, multiple, spread) => {
      const { effects, fit } = fittedResponse(1);
      fit.warnings = ['blocks_differ'];
      fit.blocks_differ = { difference: null, ratio, residual_sd_multiple: multiple };
      await renderEffects(effects);
      await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
      expect(screen.getByText(/^Blocks differ/)).toHaveTextContent(`Blocks differ by ${spread}`);
    }
  );
});

it('shows the split-plot denominator stratum for each term', async () => {
  const { effects, fit } = fittedResponse();
  fit.whole_plot_error = { sum_of_squares: 4.5, df: 2 };
  fit.terms = fit.terms
    .filter((term) => term.factors.length > 0)
    .map((term) => ({
      ...term,
      error_stratum:
        term.factors.length === 1 && term.factors[0] === 'Temperature' ? 'whole_plot' : 'sub_plot',
    }));
  await renderEffects(effects);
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

it('shows square terms and the stationary point with its range for each factor', async () => {
  const { effects, fit } = fittedResponse();
  fit.model = 'full_quadratic';
  fit.factor_coding = {
    Temperature: { kind: 'numeric', center: '32', half_range: '2', unit: '°C' },
    IPTG: { kind: 'numeric', center: '0.3', half_range: '0.2', unit: 'mM' },
  };
  fit.design_points = fit.design_points.map((point, index) => ({
    ...point,
    levels: [index & 4 ? '34' : '30', index & 2 ? '0.5' : '0.1'],
    coded: [index & 4 ? 1 : -1, index & 2 ? 1 : -1],
  }));
  fit.terms.push({ ...fit.terms[1], factors: ['Temperature', 'Temperature'] });
  fit.cells = [];
  fit.canonical_analysis = {
    classification: 'maximum',
    eigenvalues: [-2, -1],
    surfaces: [
      {
        levels: [],
        stationary_point: [
          { factor: 'Temperature', coded: 0.25, natural: '32.5', in_range: true },
          { factor: 'IPTG', coded: 1.00002, natural: '0.500004', in_range: false },
        ],
      },
    ],
  };

  await renderEffects(effects);
  const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
  expect(panel.getByRole('rowheader', { name: 'Temperature²' })).toBeVisible();
  expect(
    panel.getByRole('heading', { name: 'Stationary point of the fitted surface' })
  ).toBeVisible();
  expect(panel.getByText('maximum')).toBeVisible();
  expect(panel.getByText('-2, -1')).toBeVisible();
  expect(panel.getByRole('columnheader', { name: 'Factor range' })).toBeVisible();
  expect(panel.getByRole('row', { name: 'Temperature 0.25 32.5 °C Within' })).toBeVisible();
  expect(panel.getByRole('row', { name: 'IPTG 1.00002 0.500004 mM Outside' })).toBeVisible();
});

it('shows when a censored response withholds the fit', async () => {
  const effects = structuredClone(effectsPayload);
  effects.responses[0] = {
    ...effects.responses[0],
    outcome: 'withheld',
    fit: null,
    withheld: 'censored_response',
    exclusions: { censored_response: 1 },
  };

  await renderEffects(effects);

  const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
  expect(panel.getByText('Censored response')).toBeVisible();
  expect(panel.getByText('1 censored unit')).toBeVisible();
});

it('shows one selected response and its status while filtering or navigating by keyboard', async () => {
  const user = userEvent.setup();
  await renderEffects(effectsPayload);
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
