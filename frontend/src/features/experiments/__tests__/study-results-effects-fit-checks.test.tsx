import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

describe('Effects fit checks', () => {
  it('shows pure error, both F tests, and both fit warnings', async () => {
    const effects = structuredClone(effectsPayload);
    const fit = effects.responses[0].fit!;
    fit.fit_checks = {
      pure_error: { sum_of_squares: 0.02, df: 3, f_statistic: null, p_value: null, reason: null },
      lack_of_fit: { sum_of_squares: 0.9, df: 2, f_statistic: 67.5, p_value: 0.0032, reason: null },
      curvature: { sum_of_squares: 0.8, df: 1, f_statistic: 120, p_value: 0.0016, reason: null },
    };
    fit.warnings = ['lack_of_fit_resolved', 'curvature_resolved'];
    await renderAt('/', <EffectsView effects={effects} />);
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
    const effects = structuredClone(effectsPayload);
    const fit = effects.responses[1].fit!;
    fit.warnings = ['blocks_differ'];
    fit.blocks_differ = { difference: null, ratio: 1.00003, residual_sd_multiple: 1.00004 };
    await renderAt('/', <EffectsView effects={effects} />);
    await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
    expect(
      screen.getByText('Blocks differ by a factor of 1.00003 (1.00004 times the residual SD)')
    ).toBeVisible();
  });

  it('shows unavailable fit checks with their reasons on the log scale', async () => {
    await renderAt('/', <EffectsView effects={effectsPayload} />);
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
