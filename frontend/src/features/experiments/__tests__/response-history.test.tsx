import { screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { ResponseHistory } from '../components/response-history';
import { historyEntry, ids } from './study-results-fixtures';

vi.mock('@/lib/api/endpoints/experiment-responses', () => ({
  experimentResponsesAPI: { history: vi.fn(), diff: vi.fn() },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

async function executionLabelFor(createdAt: string) {
  vi.mocked(experimentResponsesAPI.history).mockResolvedValue({
    experiment_id: ids.experiment,
    response_id: ids.response,
    run_id: ids.run,
    entries: [historyEntry({ created_at: createdAt })],
    total: 1,
    limit: 20,
    offset: 0,
  });
  renderWithProviders(
    <ResponseHistory
      experimentId={ids.experiment}
      target={{
        runId: ids.run,
        runName: 'Run A',
        responseId: ids.response,
        responseLabel: 'Peak titer',
      }}
      onClose={() => {}}
    />
  );
  const execution = await screen.findByRole('listitem');
  return within(execution).getByText(/^13\.5 frozen g\/L/).textContent;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('Response history execution label', () => {
  it('prints when the execution was retained in the en-GB form', async () => {
    expect(await executionLabelFor('2025-02-19T12:00:00Z')).toMatch(
      /^13\.5 frozen g\/L · 19 Feb 2025, \d{2}:\d{2} \S+$/
    );
  });

  it('prints an unparseable retention time as a dash', async () => {
    expect(await executionLabelFor('not-a-date')).toBe('13.5 frozen g/L · --');
  });
});
