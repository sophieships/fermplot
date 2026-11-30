import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError } from '@/lib/api/errors';
import { EventsTab } from '../events-tab';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { getEvents: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runsAPI } from '@/lib/api/endpoints/runs';

function eventsFor(runId: string, eventType: string) {
  return {
    run_id: runId,
    total: 1,
    events: [
      {
        id: `${runId}-event`,
        event_type: eventType,
        event_ts_utc: null,
        time_source: 'manual',
        description: null,
        created_at: '2026-08-17T00:00:00Z',
        created_by: 'operator',
      },
    ],
  };
}

function renderTab(ui: ReactNode) {
  const client = createTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(ui, { wrapper });
}

describe('EventsTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.getEvents).mockImplementation(async (runId: string) =>
      runId === 'run-a' ? eventsFor('run-a', 'Feed started') : eventsFor('run-b', 'Harvest')
    );
  });

  it("shows the newly selected run's events after a run switch", async () => {
    const view = renderTab(<EventsTab runId="run-a" dataRevision="1" />);
    expect(await screen.findByText('Feed started')).toBeInTheDocument();

    view.rerender(<EventsTab runId="run-b" dataRevision="4" />);

    expect(await screen.findByText('Harvest')).toBeInTheDocument();
    expect(screen.queryByText('Feed started')).not.toBeInTheDocument();
  });

  it('retries a failed read and then lists the events', async () => {
    vi.mocked(runsAPI.getEvents).mockRejectedValueOnce(
      new APIError(503, 'Service Unavailable', { detail: 'Events are unavailable' })
    );
    renderTab(<EventsTab runId="run-a" dataRevision="1" />);

    expect(await screen.findByText('Events are unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('Feed started')).toBeInTheDocument();
    expect(screen.queryByText('Events are unavailable')).not.toBeInTheDocument();
  });

  it('says so when the run has no events', async () => {
    vi.mocked(runsAPI.getEvents).mockResolvedValue({ run_id: 'run-a', total: 0, events: [] });
    renderTab(<EventsTab runId="run-a" dataRevision="1" />);

    expect(await screen.findByText('No events recorded for this run.')).toBeInTheDocument();
  });
});
