import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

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

it('shows square terms and the stationary point with its range for each factor', async () => {
  const { effects, fit } = fittedResponse();
  fit.model = 'full_quadratic';
  fit.factor_coding = {
    Temperature: { kind: 'numeric', center: '32', half_range: '2', unit: '°C' },
    IPTG: { kind: 'numeric', center: '0.3', half_range: '0.2', unit: 'mM' },
  };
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
