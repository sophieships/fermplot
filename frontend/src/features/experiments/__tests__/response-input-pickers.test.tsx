import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/__tests__/test-utils';
import {
  type ResponseInputRun,
  responseInputAPI,
} from '@/lib/api/endpoints/response-input-discovery';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import {
  ResponseBindingsEditor,
  ResponseSavedBindings,
} from '../components/response-bindings-editor';
import type { SpecDraft } from '../lib/response-spec-drafts';

vi.mock(
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({
      responseInputAPI: {
        runs: vi.fn(),
        acquisitions: vi.fn(),
        events: vi.fn(),
        phases: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>
);
const auth = vi.hoisted(() => ({ scopeKey: 'person:workspace' }));
const signedInAs = () => auth;
const study = {
  experiment_id: 'ffffffff-1111-4222-8333-444444444444',
  record_revision: '3',
  context_revision: '4',
};
const run: ResponseInputRun = {
  id: 'aaaaaaaa-1111-4222-8333-444444444444',
  name: 'Fermenter A',
  data_revision: '5',
  status: RunStatus.COMPLETED,
  membership: 'home',
  reference_id: null,
  reference_label: null,
};
const acquisition = {
  id: 'bbbbbbbb-1111-4222-8333-444444444444',
  run_id: run.id,
  source_kind: 'timeseries' as const,
  identity_status: 'recorded' as const,
  native_origin: { schema_version: 1 as const, kind: 'absolute_utc' as const },
  instrument_label: 'Probe',
  channel_label: 'A',
  technical_replicate_label: null,
};
const acquisitionPage = (current = run): ResponseAcquisitionPage => ({
  context: { study, run: current },
  acquisitions: [acquisition],
  total: 51,
  limit: 50,
  offset: 0,
  selection_mode: 'page',
});
const props = {
  experimentId: study.experiment_id,
  kind: 'acquisition' as const,
  sourceKind: 'measurements' as const,
  bindings: [],
  disabled: false,
  onChange: vi.fn(),
};
type ResponseAcquisitionPage = Awaited<ReturnType<typeof responseInputAPI.acquisitions>>;

beforeEach(() => {
  vi.clearAllMocks();
  for (const method of Object.values(responseInputAPI)) vi.mocked(method).mockReset();
  auth.scopeKey = 'person:workspace';
  vi.mocked(responseInputAPI.runs).mockImplementation(async (_id, params) => ({
    study,
    runs: [run],
    total: 51,
    limit: params.ids?.length ?? 50,
    offset: params.offset ?? 0,
    selection_mode: params.ids ? 'explicit' : 'page',
  }));
  vi.mocked(responseInputAPI.acquisitions).mockResolvedValue(acquisitionPage());
});

describe('Response binding discovery', () => {
  it('labels an unknown membership and disables binding without querying instances', async () => {
    const user = userEvent.setup();
    vi.mocked(responseInputAPI.runs).mockResolvedValue({
      study,
      runs: [{ ...run, membership: 'external' as ResponseInputRun['membership'] }],
      total: 1,
      limit: 50,
      offset: 0,
      selection_mode: 'page',
    });
    await renderWithProviders(<ResponseBindingsEditor {...props} />, { auth: signedInAs });
    expect(
      await screen.findByRole('option', { name: 'Fermenter A · Unknown membership' })
    ).toBeVisible();
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    expect(screen.getByRole('option', { name: 'Choices unavailable for this run' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
    expect(responseInputAPI.acquisitions).not.toHaveBeenCalled();
  });

  it('leaves a saved acquisition unresolved when its scientific source is unknown', async () => {
    await renderWithProviders(
      <ResponseSavedBindings
        {...props}
        sourceKind={'future_source' as SpecDraft['sourceKind']}
        bindings={[{ run_id: run.id, instance_id: acquisition.id }]}
      />,
      { auth: signedInAs }
    );
    expect(await screen.findByText(/Unknown acquisition source/)).toBeVisible();
    expect(await screen.findByText('Fermenter A · Experiment run')).toBeVisible();
    expect(responseInputAPI.acquisitions).not.toHaveBeenCalled();
  });

  it('requires reference opt-in, labels membership, and clears choices on pagination and source changes', async () => {
    const user = userEvent.setup();
    const reference: ResponseInputRun = {
      ...run,
      membership: 'reference',
      reference_id: acquisition.id,
      reference_label: 'Baseline',
      status: RunStatus.ARCHIVED,
    };
    vi.mocked(responseInputAPI.runs).mockImplementation(async (_id, params) => ({
      study,
      runs: params.include_references ? [reference] : [],
      total: 51,
      limit: 50,
      offset: params.offset ?? 0,
      selection_mode: 'page',
    }));
    vi.mocked(responseInputAPI.acquisitions).mockResolvedValue(acquisitionPage(reference));
    const view = await renderWithProviders(<ResponseBindingsEditor {...props} />, {
      auth: signedInAs,
    });
    await waitFor(() =>
      expect(responseInputAPI.runs).toHaveBeenCalledWith(
        study.experiment_id,
        expect.objectContaining({ include_references: false }),
        expect.anything()
      )
    );
    await user.click(screen.getByLabelText('Include current reference runs'));
    await user.selectOptions(await screen.findByLabelText('Run'), run.id);
    await screen.findByRole('option', { name: 'Probe · A' });
    expect(screen.getByRole('option', { name: /Fermenter A/ })).toHaveTextContent(
      'Reference: Baseline · Archived'
    );
    expect(responseInputAPI.acquisitions).toHaveBeenLastCalledWith(
      study.experiment_id,
      run.id,
      expect.objectContaining({ as_reference: true, source_kind: 'timeseries', limit: 50 }),
      expect.anything()
    );
    await user.selectOptions(screen.getByLabelText('Acquisition in that run'), acquisition.id);
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'Next acquisitions' }));
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
    await waitFor(() =>
      expect(responseInputAPI.acquisitions).toHaveBeenLastCalledWith(
        study.experiment_id,
        run.id,
        expect.objectContaining({ offset: 50 }),
        expect.anything()
      )
    );
    await user.selectOptions(screen.getByLabelText('Acquisition in that run'), acquisition.id);
    await user.click(screen.getByRole('button', { name: 'Next runs' }));
    expect(screen.getByLabelText('Run')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
    view.rerender(<ResponseBindingsEditor {...props} sourceKind="assay_results" />);
    expect(screen.getByLabelText('Include current reference runs')).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
  });

  it('resolves saved IDs outside browse pages and retains a hidden reference until explicit removal', async () => {
    const user = userEvent.setup();
    vi.mocked(responseInputAPI.runs).mockImplementation(async (_id, params) => {
      if (params.ids) throw new APIError(404, 'Not Found', { detail: { code: 'not_found' } });
      return { study, runs: [], total: 0, limit: 50, offset: 0, selection_mode: 'page' };
    });
    await renderWithProviders(
      <ResponseBindingsEditor
        {...props}
        bindings={[{ run_id: run.id, instance_id: acquisition.id }]}
      />,
      { auth: signedInAs }
    );
    await screen.findByText(/Run unavailable/);
    expect(responseInputAPI.runs).toHaveBeenCalledWith(
      study.experiment_id,
      { ids: [run.id], include_references: true, include_archived: true },
      expect.anything()
    );
    expect(responseInputAPI.acquisitions).not.toHaveBeenCalled();
    expect(props.onChange).not.toHaveBeenCalled();
    expect(screen.getByText(/saved binding is retained/)).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: `Remove acquisition binding for ${run.id}` })
    );
    expect(props.onChange).toHaveBeenCalledWith([]);
  });

  it('does not admit late choices after scope change or a denied replacement page', async () => {
    const user = userEvent.setup();
    let settle!: (page: ResponseAcquisitionPage) => void;
    vi.mocked(responseInputAPI.acquisitions).mockImplementation(
      () =>
        new Promise((resolve) => {
          settle = resolve;
        })
    );
    const view = await renderWithProviders(<ResponseBindingsEditor {...props} />, {
      auth: signedInAs,
    });
    await screen.findByRole('option', { name: /Fermenter A/ });
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    await waitFor(() => expect(responseInputAPI.acquisitions).toHaveBeenCalled());
    auth.scopeKey = 'person:other-workspace';
    vi.mocked(responseInputAPI.runs).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'not_found' } })
    );
    view.rerender(<ResponseBindingsEditor {...props} />);
    await act(async () => settle(acquisitionPage()));
    await screen.findByRole('button', { name: 'Retry' });
    expect(screen.getByText('API Error: 404 Not Found')).toBeVisible();
    expect(screen.queryByRole('option', { name: /Probe/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bind run to acquisition' })).toBeDisabled();
  });

  it('resolves selected event metadata with reference authority and preserves untimed labels', async () => {
    const reference: ResponseInputRun = {
      ...run,
      membership: 'reference',
      reference_label: 'Control',
      reference_id: acquisition.id,
    };
    vi.mocked(responseInputAPI.runs).mockResolvedValue({
      study,
      runs: [reference],
      total: 500,
      limit: 1,
      offset: 0,
      selection_mode: 'explicit',
    });
    vi.mocked(responseInputAPI.events).mockResolvedValue({
      context: { study, run: reference },
      events: [
        {
          id: acquisition.id,
          event_type: 'Feed',
          event_kind: 'feed_start',
          event_ts_utc: null,
          time_source: 'unknown',
        },
      ],
      total: 500,
      limit: 1,
      offset: 0,
      selection_mode: 'explicit',
    });
    await renderWithProviders(
      <ResponseBindingsEditor
        {...props}
        kind="event"
        bindings={[{ run_id: run.id, instance_id: acquisition.id }]}
      />,
      { auth: signedInAs }
    );
    await screen.findByText(/Feed · Untimed/);
    expect(responseInputAPI.events).toHaveBeenCalledWith(
      study.experiment_id,
      run.id,
      { ids: [acquisition.id], as_reference: true },
      expect.anything()
    );
  });
});

describe('Event and phase choices', () => {
  const eventId = (n: number) => `cccccccc-1111-4222-8333-44444444444${n}`;
  const pageOf = {
    context: { study, run },
    total: 53,
    limit: 50,
    offset: 50,
    selection_mode: 'page' as const,
  };

  it('numbers events that would read the same by their position across pages', async () => {
    const user = userEvent.setup();
    vi.mocked(responseInputAPI.events).mockResolvedValue({
      ...pageOf,
      events: [
        {
          id: eventId(1),
          event_type: 'Feed',
          event_kind: 'feed_start',
          event_ts_utc: null,
          time_source: 'unknown',
        },
        {
          id: eventId(2),
          event_type: 'Feed',
          event_kind: 'feed_start',
          event_ts_utc: null,
          time_source: 'unknown',
        },
        {
          id: eventId(3),
          event_type: 'Harvest',
          event_kind: 'final_harvest',
          event_ts_utc: null,
          time_source: 'unknown',
        },
      ],
    });
    await renderWithProviders(<ResponseBindingsEditor {...props} kind="event" />, {
      auth: signedInAs,
    });
    await screen.findByRole('option', { name: /Fermenter A/ });
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    await screen.findByRole('option', { name: 'Harvest · Untimed' });
    expect(
      screen.getAllByRole('option', { name: /^Feed/ }).map((option) => option.textContent)
    ).toEqual(['Feed · Untimed · Event 51', 'Feed · Untimed · Event 52']);
    await user.selectOptions(screen.getByLabelText('Event in that run'), eventId(3));
    await user.click(screen.getByRole('button', { name: 'Bind run to event' }));
    expect(props.onChange).toHaveBeenCalledWith([
      { run_id: run.id, instance_id: eventId(3), event_kind: 'final_harvest' },
    ]);
  });

  it('names an event-bounded phase without the event id', async () => {
    const user = userEvent.setup();
    const phase = {
      phase_type: 'Fed-batch',
      start_event_id: eventId(1),
      end_event_id: null,
      start_ts_utc: null,
      end_ts_utc: null,
      start_time_hours: null,
      end_time_hours: 48,
    };
    vi.mocked(responseInputAPI.phases).mockResolvedValue({
      ...pageOf,
      phases: [
        { ...phase, id: eventId(4) },
        { ...phase, id: eventId(5) },
        { ...phase, id: eventId(6), end_time_hours: 72 },
      ],
    });
    await renderWithProviders(<ResponseBindingsEditor {...props} kind="phase" />, {
      auth: signedInAs,
    });
    await screen.findByRole('option', { name: /Fermenter A/ });
    await user.selectOptions(screen.getByLabelText('Run'), run.id);
    await screen.findByRole('option', { name: 'Fed-batch · Event – 72 h (native)' });
    expect(
      screen.getAllByRole('option', { name: /48 h/ }).map((option) => option.textContent)
    ).toEqual([
      'Fed-batch · Event – 48 h (native) · Phase 51',
      'Fed-batch · Event – 48 h (native) · Phase 52',
    ]);
  });
});
