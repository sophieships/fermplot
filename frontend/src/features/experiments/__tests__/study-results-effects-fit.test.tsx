import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { EffectsView } from '../components/results-effects';
import { CanonicalAnalysis } from '../components/results-effects-canonical';
import { TermsTable } from '../components/results-effects-terms';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

function fittedResponse(index = 0) {
  const effects = structuredClone(effectsPayload);
  const fit = effects.responses[index].fit;
  if (!fit) throw new Error('Expected a fitted response');
  return { effects, fit };
}

async function renderEffects(effects = effectsPayload) {
  await renderAt('/', <EffectsView effects={effects} />);
}

describe('Effects fit checks', () => {
  it('marks only terms affected by level rounding in saved results', () => {
    const { effects, fit } = fittedResponse();
    fit.terms[1].level_sensitive = true;
    const response = EffectsEvidenceSchema.parse(effects.responses[0]);
    if (!response.fit || 'kind' in response.fit) throw new Error('Expected term tests');
    render(<TermsTable fit={response.fit} label="Titer" />);
    const table = within(screen.getByRole('region', { name: 'Terms for Titer' }));
    const warning = table.getByText(/depends on rounding the entered levels/);
    expect(warning).toBeVisible();
    expect(warning.closest('th')).toHaveTextContent(/^Temperature/);
  });

  it('separates sensitivity of the fit and the test without the named unit', async () => {
    const { effects, fit } = fittedResponse();
    if (fit.outlier_test.kind !== 'tested') throw new Error('Expected an outlier test');
    fit.level_sensitivity_checked = false;
    fit.residual_level_sensitive = true;
    fit.outlier_test.level_sensitive = true;
    const response = EffectsEvidenceSchema.parse(effects.responses[0]);
    if (!response.fit || 'kind' in response.fit) throw new Error('Expected a fitted response');
    effects.responses[0].fit = response.fit;
    await renderEffects(effects);
    const panel = within(screen.getByRole('region', { name: 'Effects of Titer' }));
    expect(panel.getByText(/^Residual variance falls to zero/)).toBeVisible();
    expect(panel.getByText(/^Without Flask 15, residual variance falls to zero/)).toBeVisible();
    expect(panel.getByText(/could not be checked for level rounding/)).toBeVisible();
  });

  it('shows an incomplete deletion check even when all terms were checked', async () => {
    const { effects, fit } = fittedResponse();
    if (fit.outlier_test.kind !== 'tested') throw new Error('Expected an outlier test');
    fit.level_sensitivity_checked = true;
    delete fit.outlier_test.level_sensitive;
    await renderEffects(effects);
    const warning = screen.getByText(/Could not check whether level rounding affects the outlier/);
    expect(warning).toHaveTextContent(fit.outlier_test.unit_name);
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

  it('prints a block difference above the residual SD it exceeds', async () => {
    const { effects, fit } = fittedResponse(1);
    fit.warnings = ['blocks_differ'];
    fit.blocks_differ = { difference: null, ratio: 1.00003, residual_sd_multiple: 1.00004 };
    await renderEffects(effects);
    await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
    expect(
      screen.getByText('Blocks differ by a factor of 1.00003 (1.00004 times the residual SD)')
    ).toBeVisible();
  });

  it.each([
    [1.00003, 1, 1.00003, '1.00003 g/L (1.00003 times the residual SD)', '1 on 11 df'],
    [1, 0.99996, 1.00004, '1 g/L (1.00004 times the residual SD)', '0.99996 on 11 df'],
    [
      1.0000000000000002,
      1,
      1.0000000000000002,
      '1.0000000000000002 g/L (1.0000000000000002 times the residual SD)',
      '1 on 11 df',
    ],
    [0.4123456, 0.2345208, 1.758247, '0.4123 g/L (1.758 times the residual SD)', '0.2345 on 11 df'],
    [0.00002, 0, null, '2.0e-5 g/L (residual SD is zero)', '0 on 11 df'],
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

  it.each([
    [1, null, 'a factor that rounds to 1 (residual SD is zero)'],
    [1, 3.2, 'a factor that rounds to 1 (3.2 times the residual SD)'],
    [1.0000000000000002, 3.2, 'a factor of 1.0000000000000002 (3.2 times the residual SD)'],
  ])('explains a block ratio of %s that is %s residual SDs', async (ratio, multiple, spread) => {
    const { effects, fit } = fittedResponse(1);
    fit.warnings = ['blocks_differ'];
    fit.blocks_differ = { difference: null, ratio, residual_sd_multiple: multiple };
    await renderEffects(effects);
    await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
    expect(screen.getByText(/^Blocks differ/)).toHaveTextContent(`Blocks differ by ${spread}`);
  });

  it('shows unavailable fit checks with their reasons on the log scale', async () => {
    await renderEffects();
    await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
    const panel = within(screen.getByRole('region', { name: 'Effects of Titer (log)' }));

    expect(panel.getByRole('heading', { name: 'Fit checks (log scale)' })).toBeVisible();
    expect(panel.getByText('Lack of fit').parentElement).toHaveTextContent(
      'No lack-of-fit degrees of freedom'
    );
    expect(panel.getByText('Curvature').parentElement).toHaveTextContent(
      'Requires two non-center levels per numeric factor and a center run'
    );
  });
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

it('distinguishes the stored surface from its classification on unrounded levels', () => {
  const { effects, fit } = fittedResponse();
  fit.model = 'full_quadratic';
  fit.canonical_analysis = {
    classification: 'ridge',
    entered_classification: 'minimum',
    eigenvalues: [0, 1],
    surfaces: [{ levels: [], stationary_point: null }],
  };
  const saved = EffectsEvidenceSchema.parse(effects.responses[0]).fit;
  if (!saved || 'kind' in saved || !saved.canonical_analysis) throw new Error('Expected a surface');
  render(<CanonicalAnalysis fit={saved} analysis={saved.canonical_analysis} />);
  expect(screen.getByText('Fitted classification').parentElement).toHaveTextContent('ridge');
  expect(screen.getByText('With unrounded levels').parentElement).toHaveTextContent('minimum');
  expect(screen.getByText('No unique stationary point')).toBeVisible();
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
          { factor: 'IPTG', coded: 1.5, natural: '0.6', in_range: false },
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
  expect(panel.getByRole('row', { name: 'IPTG 1.5 0.6 mM Outside' })).toBeVisible();
});

it.each([
  [
    'just outside the range',
    { coded: 1.0000299999999998, natural: '1.0000299999999998', in_range: false },
    { center: '0', half_range: '1', levels: ['-1', '1'], codes: [-1, 1] },
    '1.00003 1.00003 mM Outside',
  ],
  [
    'below a range of other units',
    { coded: -1.00002, natural: '29.99996', in_range: false },
    { center: '32', half_range: '2', levels: ['30', '34'], codes: [-1, 1] },
    '-1.00002 29.99996 mM Outside',
  ],
  [
    'past the largest deviation that counts as inside',
    { coded: 1.000000002, natural: '1.000000002', in_range: false },
    { center: '0', half_range: '1', levels: ['-1', '1'], codes: [-1, 1] },
    '1.000000002 1.000000002 mM Outside',
  ],
  [
    'past the range within the fitted tolerance',
    { coded: 1.0000000005, natural: '1.0000000005', in_range: true },
    { center: '0', half_range: '1', levels: ['-1', '1'], codes: [-1, 1] },
    '1.0000000005 1.0000000005 mM Within tolerance',
  ],
  [
    'at an endpoint that cannot be stored as a number',
    { coded: 1, natural: '0.999999999999999999', in_range: true },
    {
      center: '0',
      half_range: '0.999999999999999999',
      levels: ['-0.999999999999999999', '0.999999999999999999'],
      codes: [-1, 1],
    },
    '1 0.999999999999999999 mM Within',
  ],
  [
    'above a narrow range that four figures cross completely',
    { coded: 2, natural: '1.00011', in_range: false },
    { center: '1.00009', half_range: '0.00001', levels: ['1.00008', '1.00010'], codes: [-1, 1] },
    '2 1.00011 mM Outside',
  ],
  [
    'above a high level with the same binary64 representation',
    { coded: 2, natural: '1.000000000000000004', in_range: false },
    {
      center: '1.000000000000000002',
      half_range: '0.000000000000000001',
      levels: ['1.000000000000000001', '1.000000000000000003'],
      codes: [-1, 1],
    },
    '2 1.000000000000000004 mM Outside',
  ],
  [
    'inside an axial level that rounds up',
    { coded: 1.68179, natural: '1.68179', in_range: true },
    {
      center: '0',
      half_range: '1',
      levels: ['-1.681793', '1.681793'],
      codes: [-1.681793, 1.681793],
    },
    '1.68179 1.68179 mM Within',
  ],
  [
    'outside a range too narrow for the figures of a number',
    { coded: 1.00001, natural: '1000000000.00100001', in_range: false },
    {
      center: '1000000000',
      half_range: '0.001',
      levels: ['999999999.999', '1000000000.001'],
      codes: [-1, 1],
    },
    '1.00001 1000000000.00100001 mM Outside',
  ],
])(
  'prints a stationary coordinate %s',
  async (_, coordinate, { center, half_range, levels, codes }, text) => {
    const { effects, fit } = fittedResponse();
    fit.factor_coding.IPTG = { kind: 'numeric', center, half_range, unit: 'mM' };
    fit.design_points = fit.design_points.map((point, index) => ({
      ...point,
      levels: [point.levels[0], levels[index % 2]],
      coded: [point.coded[0], codes[index % 2]],
    }));
    fit.canonical_analysis = {
      classification: 'maximum',
      eigenvalues: [-1],
      surfaces: [{ levels: [], stationary_point: [{ factor: 'IPTG', ...coordinate }] }],
    };
    await renderEffects(effects);
    const heading = screen.getByRole('columnheader', { name: 'Factor range' });
    const row = within(heading.closest('table')!).getByRole('row', { name: /^IPTG/ });
    expect(row).toHaveAccessibleName(`IPTG ${text}`);
  }
);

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
  await renderEffects();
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
