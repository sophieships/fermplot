import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError } from '@/lib/api/errors';
import { EventsTab } from '../events-tab';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { getEvents: vi.fn(), eventKinds: vi.fn(), updateEvent: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { TestAuthProvider } from '@/__tests__/test-app';
import { runsAPI } from '@/lib/api/endpoints/runs';

function eventsFor(runId: string, eventType: string) {
  return {
    run_id: runId,
    total: 1,
    events: [
      {
        id: `${runId}-event`,
        event_type: eventType,
        event_kind: 'feed_start',
        kind_origin: {
          kind: 'default_rule' as const,
          rule_id: 'event_kind_from_label',
          version: 1,
          source_label: eventType,
        },
        trigger: null,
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
    <QueryClientProvider client={client}>
      <TestAuthProvider>{children}</TestAuthProvider>
    </QueryClientProvider>
  );
  return render(ui, { wrapper });
}

describe('EventsTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.eventKinds).mockResolvedValue([
      {
        code: 'feed_start',
        label: 'Batch end or feed start',
        position: 1,
        aliases: [],
        retired_at: null,
      },
      { code: 'transfer', label: 'Transfer', position: 2, aliases: [], retired_at: null },
      {
        code: 'induction',
        label: 'Induction or production start',
        position: 3,
        aliases: [],
        retired_at: null,
      },
      {
        code: 'temperature_shift',
        label: 'Temperature shift',
        position: 4,
        aliases: [],
        retired_at: null,
      },
    ]);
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

  it('shows the kind beside the source label and saves a transfer trigger', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.updateEvent).mockResolvedValue({
      receipt_id: 'receipt',
      operation: 'run.event.update',
      idempotency_key: 'test-key',
      status_code: 200,
      committed_at: '2026-08-17T00:00:00Z',
      result: { kind: 'run_event', id: 'run-a-event', data_revision: '2' },
    });
    renderTab(<EventsTab runId="run-a" dataRevision="1" canEdit />);
    const row = await screen.findByRole('row', { name: /Feed started Batch end or feed start/ });
    await user.click(within(row).getByRole('button', { name: 'Edit kind' }));
    const kind = screen.getByLabelText('Kind');
    expect(screen.queryByLabelText('Trigger')).not.toBeInTheDocument();
    await user.selectOptions(kind, 'induction');
    expect(screen.getByLabelText('Trigger')).toBeInTheDocument();
    await user.selectOptions(kind, 'temperature_shift');
    expect(screen.queryByLabelText('Trigger')).not.toBeInTheDocument();
    await user.selectOptions(kind, 'transfer');
    await user.selectOptions(screen.getByLabelText('Trigger'), 'time');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(runsAPI.updateEvent).toHaveBeenCalledWith(
      'run-a',
      'run-a-event',
      { event_kind: 'transfer', trigger: { kind: 'time' }, change_reason: 'correction' },
      '1',
      expect.any(String)
    );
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
