import { screen, within } from '@testing-library/react';
import { afterAll, beforeAll, expect, it, vi } from 'vitest';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { renderWithProviders } from '@/__tests__/test-utils';
import { OverviewTab } from '@/features/runs/components/overview-tab';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: {
    list: vi.fn().mockResolvedValue({ analysis_runs: [] }),
  },
}));

beforeAll(() => {
  vi.stubEnv('TZ', 'America/Los_Angeles');
});

afterAll(() => {
  vi.unstubAllEnvs();
});

async function renderOverview(timezone: string | null) {
  const run = runDetailFixture({
    timezone,
    run_start_ts_utc: '2026-06-30T08:50:00Z',
    run_end_ts_utc: '2026-07-01T05:20:00Z',
  });
  await renderWithProviders(<OverviewTab run={run} />, { url: `/runs/${run.id}?tab=overview` });
}

function timeValue(label: string) {
  return within(screen.getByText(label).parentElement as HTMLElement).getByRole('definition');
}

it('shows the run clock followed by your time when the zones differ', async () => {
  await renderOverview('America/New_York');

  expect(timeValue('Start time')).toHaveTextContent(
    /^30 Jun 2026, 04:50 GMT-4\s*30 Jun 2026, 01:50 GMT-7 \(your time\)$/
  );
  expect(timeValue('End time')).toHaveTextContent(
    /^1 Jul 2026, 01:20 GMT-4\s*30 Jun 2026, 22:20 GMT-7 \(your time\)$/
  );
});

it.each([
  ['the zones match', 'America/Los_Angeles'],
  ['the run has no zone', null],
])('shows just one clock when %s', async (_case, timezone) => {
  await renderOverview(timezone);

  expect(timeValue('Start time')).toHaveTextContent(/^30 Jun 2026, 01:50 GMT-7$/);
  expect(timeValue('End time')).toHaveTextContent(/^30 Jun 2026, 22:20 GMT-7$/);
  expect(screen.queryByText(/your time/)).not.toBeInTheDocument();
});
