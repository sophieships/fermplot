import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

it('shows square terms and the stationary point with its range for each factor', async () => {
  const effects = structuredClone(effectsPayload);
  const fit = effects.responses[0].fit!;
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

  await renderAt('/', <EffectsView effects={effects} />);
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
