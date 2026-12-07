import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

it('shows the same one-sided bounds for a failed limit and its prediction', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  const fit = response.fit!;
  fit.candidates = [
    {
      coded: { Temperature: '30', IPTG: '0.1' },
      natural: { Temperature: '30', IPTG: '0.1' },
      prediction: {
        estimate: 8,
        confidence: [7, 9],
        prediction: [6, 10],
        one_sided: [6.5, 9.5],
        support: { status: 'tested', leverage: 0.4, max_leverage: 0.6 },
        runs: 1,
        block: null,
      },
      limits: [
        {
          response_id: '381737ce-0f38-4152-9bd9-7ce83fd316d7',
          label: 'Acetate',
          unit: 'g/L',
          lower: null,
          upper: 2,
          verdict: 'fail',
          bounds: [2.05, 2.35],
          prediction: {
            estimate: 2.2,
            confidence: [2.15, 2.25],
            prediction: [1.9, 2.5],
            one_sided: [2.05, 2.35],
            support: { status: 'tested', leverage: 0.5, max_leverage: 0.7 },
            runs: 1,
            block: null,
          },
          reason: null,
        },
      ],
      on_leverage_boundary: false,
      on_box_face: false,
    },
  ];

  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Candidate for confirmation' }));
  expect(section.getByText('each limit at 95% for one new run')).toBeVisible();
  const acetate = within(section.getByRole('row', { name: /Acetate/ }));
  const [prediction, , verdict] = acetate.getAllByRole('cell');
  expect(within(prediction).getByText('2.2 g/L')).toBeVisible();
  expect(within(prediction).getByText('2.05 to 2.35 g/L')).toBeVisible();
  expect(within(verdict).getByText('fail')).toBeVisible();
  expect(within(verdict).getByText('2.05 to 2.35 g/L')).toBeVisible();
});
