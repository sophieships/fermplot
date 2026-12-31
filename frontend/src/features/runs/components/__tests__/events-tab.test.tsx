import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import { RUN_EVENTS } from '@/features/runs/__tests__/run-detail-page';
import type { EventPreview, RunEventsResponse } from '@/lib/api/endpoints/runs';
import { EventsTab } from '../events-tab';

const EVENT = '/api/runs/{run_id}/events/{event_id}';

function eventsFor(runId: string, eventType: string): RunEventsResponse {
  return {
    run_id: runId,
    total: 1,
    events: [
      {
        id: `${runId}-event`,
        event_type: eventType,
        event_kind: 'feed_start',
        kind_origin: {
          kind: 'default_rule',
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

const kind = (code: string, label: string, position: number) => ({
  code,
  label,
  position,
  aliases: [],
  retired_at: null,
});

function serve() {
  const api = stubApiFetch();
  api.on('get', '/api/event-kinds', [
    kind('feed_start', 'Batch end or feed start', 1),
    kind('transfer', 'Transfer', 2),
    kind('induction', 'Induction or production start', 3),
    kind('temperature_shift', 'Temperature shift', 4),
  ]);
  api.on('get', RUN_EVENTS, ({ pathParams }) =>
    pathParams.run_id === 'run-a'
      ? eventsFor('run-a', 'Feed started')
      : eventsFor('run-b', 'Harvest')
  );
  return api;
}

async function readColumns(file: File) {
  await renderApp(<EventsTab runId="run-a" dataRevision="1" canEdit />);
  await userEvent.click(await screen.findByRole('button', { name: 'Import events' }));
  await userEvent.upload(await screen.findByLabelText('CSV or Excel file'), file);
  await userEvent.click(screen.getByRole('button', { name: 'Read columns' }));
  await userEvent.selectOptions(await screen.findByLabelText('Time column'), '0');
  await userEvent.selectOptions(screen.getByLabelText('Event label'), '1');
}

describe('EventsTab', () => {
  it("shows the newly selected run's events after a run switch", async () => {
    serve();
    const view = await renderApp(<EventsTab runId="run-a" dataRevision="1" />);
    expect(await screen.findByText('Feed started')).toBeInTheDocument();

    view.rerender(<EventsTab runId="run-b" dataRevision="4" />);

    expect(await screen.findByText('Harvest')).toBeInTheDocument();
    expect(screen.queryByText('Feed started')).not.toBeInTheDocument();
  });

  it('shows the kind beside the source label and saves a transfer trigger', async () => {
    const api = serve();
    api.on('patch', EVENT, commandReceipt('run.event.update', 'run_event', 'run-a-event', '2'));
    await renderApp(<EventsTab runId="run-a" dataRevision="1" canEdit />);
    const row = await screen.findByRole('row', { name: /Feed started Batch end or feed start/ });
    await userEvent.click(within(row).getByRole('button', { name: 'Edit kind' }));
    const kind = screen.getByLabelText('Kind');
    expect(screen.queryByLabelText('Trigger')).not.toBeInTheDocument();
    await userEvent.selectOptions(kind, 'induction');
    expect(screen.getByLabelText('Trigger')).toBeInTheDocument();
    await userEvent.selectOptions(kind, 'temperature_shift');
    expect(screen.queryByLabelText('Trigger')).not.toBeInTheDocument();
    await userEvent.selectOptions(kind, 'transfer');
    await userEvent.selectOptions(screen.getByLabelText('Trigger'), 'time');
    await userEvent.click(screen.getByRole('radio', { name: 'Correction' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    const { pathParams, body, headers } = api.lastRequest('patch', EVENT);
    expect(pathParams).toEqual({ run_id: 'run-a', event_id: 'run-a-event' });
    expect(body).toEqual({
      event_kind: 'transfer',
      trigger: { kind: 'time' },
      change_reason: 'correction',
    });
    expect(headers.get('If-Match')).toBe('"run:run-a:1"');
    expect(headers.get('Idempotency-Key')).toBeTruthy();
  });

  it('retries a failed read and then lists the events', async () => {
    serve().on(
      'get',
      RUN_EVENTS,
      inTurn(refusal(503, 'Events are unavailable'), eventsFor('run-a', 'Feed started'))
    );
    await renderApp(<EventsTab runId="run-a" dataRevision="1" />);

    expect(await screen.findByText('Events are unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('Feed started')).toBeInTheDocument();
    expect(screen.queryByText('Events are unavailable')).not.toBeInTheDocument();
  });

  it('checks the corrected event mapping before confirming an import on an empty run', async () => {
    const api = serve();
    const preview = '/api/runs/{run_id}/event-import/preview';
    const apply = '/api/runs/{run_id}/event-import';
    const table = { sheets: [], header: ['Time', 'Event'] };
    function result(code: string): EventPreview {
      return {
        ...table,
        digest: code,
        kinds: { Pump: code },
        changes: [
          {
            run_id: 'run-a',
            run_name: 'Vessel A',
            event_id: null,
            action: 'new',
            keep: null,
            before: null,
            affects_calculations: code === 'feed_start',
            after: {
              label: 'Pump',
              kind: code,
              raw: '2',
              instant: null,
              timezone: null,
              source: {
                filename: 'events.csv',
                sheet: null,
                row: 2,
                sha256: 'a'.repeat(64),
                multiple: false,
                hours: 2,
              },
            },
          },
        ],
      };
    }
    api.on('get', RUN_EVENTS, { run_id: 'run-a', total: 0, events: [] });
    api.on('get', '/api/event-kinds', [
      kind('unassigned', 'Unassigned', 1),
      kind('feed_start', 'Feed start', 2),
    ]);
    api.on(
      'post',
      preview,
      inTurn<EventPreview>(table, result('unassigned'), result('feed_start'))
    );
    api.on('post', apply, commandReceipt('run.event.import', 'run', 'run-a', '2'));
    await readColumns(new File(['Time,Event\n2,Pump'], 'events.csv', { type: 'text/csv' }));
    const format = screen.getByLabelText('Time format');
    await userEvent.selectOptions(format, 'Day first (DD/MM/YYYY or DD.MM.YYYY)');
    expect(screen.getByLabelText('Time zone for local times')).toBeInTheDocument();
    await userEvent.selectOptions(format, 'Elapsed hours');
    expect(screen.getByText('Hour 0 is the start of the run.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Preview events' }));
    await userEvent.selectOptions(await screen.findByLabelText('Pump'), 'feed_start');
    expect(await screen.findByText('May affect calculations')).toBeInTheDocument();
    expect(api.requestsTo('post', apply)).toHaveLength(0);
    await userEvent.click(screen.getByRole('button', { name: 'Confirm changes' }));
    expect(api.lastRequest('post', apply).body).toMatchObject({
      filename: 'events.csv',
      kinds: { Pump: 'feed_start' },
      columns: { time: 0, label: 1, clock: { kind: 'elapsed', unit: 'h' } },
    });
  });

  it('shows the original file and time beside a proposed second inoculation', async () => {
    const api = serve();
    const table = { sheets: [], header: ['Time', 'Event'] };
    const source = {
      filename: 'log.csv',
      sheet: null,
      row: 2,
      sha256: 'a'.repeat(64),
      multiple: false,
      hours: 0,
    };
    const current = eventsFor('run-a', 'Inoculation');
    const event = { ...current.events[0], event_kind: 'inoculation', source };
    api.on('get', RUN_EVENTS, { ...current, events: [event] });
    api.on('get', '/api/event-kinds', [kind('inoculation', 'Inoculation', 1)]);
    api.on(
      'post',
      '/api/runs/{run_id}/event-import/preview',
      inTurn<EventPreview>(table, {
        ...table,
        digest: 'review',
        kinds: { Inoculation: 'inoculation' },
        changes: [
          {
            run_id: 'run-a',
            run_name: 'Vessel A',
            event_id: null,
            action: 'new',
            keep: null,
            before: null,
            existing_inoculation: event,
            affects_calculations: true,
            after: {
              label: 'Inoculation',
              kind: 'inoculation',
              raw: '0.5',
              instant: null,
              timezone: null,
              source: { ...source, filename: 'log (1).csv', hours: 0.5 },
            },
          },
        ],
      })
    );
    await readColumns(
      new File(['Time,Event\n0.5,Inoculation'], 'log (1).csv', { type: 'text/csv' })
    );
    await userEvent.selectOptions(screen.getByLabelText('Time format'), 'Elapsed hours');
    await userEvent.click(screen.getByRole('button', { name: 'Preview events' }));
    const row = await screen.findByRole('row', { name: /Adds another inoculation/ });
    expect(row).toHaveTextContent('Inoculation · 0 h');
    expect(row).toHaveTextContent('log.csv · row 2');
    expect(row).toHaveTextContent('Inoculation · 0.5 h');
  });

  it('says so when the run has no events', async () => {
    serve().on('get', RUN_EVENTS, { run_id: 'run-a', total: 0, events: [] });
    await renderApp(<EventsTab runId="run-a" dataRevision="1" />);

    expect(await screen.findByText('No events recorded for this run.')).toBeInTheDocument();
  });
});
