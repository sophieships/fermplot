import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderWithProviders } from '@/__tests__/test-utils';
import { checkResult, type ResultReview } from '@/lib/api/endpoints/artifacts';
import { KpiPayloadSchema } from '@/lib/validation/artifacts.schema';
import { CheckResult } from '../components/check-result';
import { ids } from './study-results-fixtures';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'viewer:w', principal: { active_workspace: { id: 'w' } } }),
}));
vi.mock('@/lib/api/endpoints/artifacts', () => ({ checkResult: vi.fn() }));

it('keeps author prose separate from native values and only widens the selection on request', async () => {
  const user = userEvent.setup();
  const kpi = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
  const review: ResultReview = {
    experiment_id: ids.experiment,
    experiment_name: 'Dose study',
    response_id: ids.response,
    response_label: 'Peak',
    note: {
      question: 'Which level?',
      intent: 'exploratory',
      narrative: [
        '<strong>A wins</strong>',
        { request: 'means', field: 'value', levels: ['A'] },
        { request: 'means', field: 'value', levels: ['missing'] },
      ],
    },
    changes: [],
    original: [ids.run],
    outside: { [ids.secondRun]: 'Second run' },
    missing: [],
    whole_current: false,
    condition_kind: 'planned',
    runs: [],
    kpi: {
      ...kpi,
      unit_symbol: 'g/L',
      statistic: 'mean',
      treatments: [
        {
          levels: [{ factor_version_id: ids.factorVersion, factor_name: 'Dose', level: 'A' }],
          value: 9,
          eligible_count: 1,
          run_ids: [ids.run],
        },
      ],
    },
    effects: null,
  };
  vi.mocked(checkResult)
    .mockResolvedValueOnce(review)
    .mockResolvedValueOnce({
      ...review,
      whole_current: true,
      effects: effectsPayload.responses[0],
    });
  await renderWithProviders(<CheckResult experimentId={ids.experiment} />);
  await user.click(screen.getByRole('button', { name: 'Open analysis draft' }));
  const file = new File(['{}'], 'draft.json', { type: 'application/json' });
  await user.upload(screen.getByLabelText(/Analysis draft/), file);
  expect(await screen.findByText('<strong>A wins</strong>')).toBeInTheDocument();
  expect(screen.getByText(/A · Value · 9 g\/L/)).toBeInTheDocument();
  expect(screen.getByText(/missing · Value · Unresolved/)).toBeInTheDocument();
  expect(screen.getByText(/Effects requires all current home runs/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Preview whole current study' }));
  const current = await screen.findByRole('table', { name: 'Current · Whole study' });
  expect(within(current).getAllByText('Effects').length).toBeGreaterThan(0);
  expect(screen.getByText(/A · Value · Unresolved/)).toBeInTheDocument();
});
