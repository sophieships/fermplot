import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement, ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { curationMutationFixture } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import { APIError } from '@/lib/api/errors';
import { CurationPanel } from '../curation-panel';

const state = vi.hoisted(() => ({ workspaceRole: null as string | null }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: {
      active_workspace: state.workspaceRole ? { role: state.workspaceRole } : null,
    },
  }),
}));

vi.mock(
  '@/lib/api/endpoints/curation',
  () =>
    ({
      curationAPI: {
        listRunActions: vi.fn(),
        listRunCurationMetrics: vi.fn(),
        listMetricMeasurements: vi.fn(),
        markInvalid: vi.fn(),
        markSuspect: vi.fn(),
        restoreQuality: vi.fn(),
        addDeviationNote: vi.fn(),
        editValue: vi.fn(),
        reverseAction: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/curation')>
);
const getIngestion = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: {
        get: getIngestion,
        listForRun: vi.fn(async () => ({ run_id: '', jobs: [] })),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { curationAPI, type StoredPoint } from '@/lib/api/endpoints/curation';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const sourceId = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const metricId = '99999999-9999-9999-9999-999999999991';

function renderPanel(ui: ReactElement) {
  const client = createTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(ui, { wrapper });
}

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

const curationAction = curationMutationFixture(runId);

describe('CurationPanel reversal UX', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.workspaceRole = 'scientist';
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: runId,
      total: 1,
      actions: [curationAction],
      limit: 50,
      offset: 0,
    });
    vi.mocked(curationAPI.listRunCurationMetrics).mockResolvedValue({
      metrics: [{ id: metricId, label: 'OD 600 (AU)', count: 1 }],
    });
    vi.mocked(curationAPI.listMetricMeasurements).mockResolvedValue({
      measurements: [
        {
          data_source_id: sourceId,
          column_name: 'OD 600 (AU)',
          row_index: 0,
          measurement_type_id: metricId,
          unit: 'AU',
          time_hours: 1,
          value_numeric: 0.5,
          curated_value_numeric: 0.5,
          curated_quality: 'good',
        },
      ],
    });
    vi.mocked(curationAPI.markSuspect).mockResolvedValue(curationAction);
    vi.mocked(curationAPI.reverseAction).mockResolvedValue({
      ...curationAction,
      action_type: 'reverse_action',
      status: 'reversed',
    });
  });

  it('rejects empty reversal reasons before calling the API', async () => {
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Reverse Mark suspect' }));
    const dialog = screen.getByRole('dialog', { name: 'Reverse curation action' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Reverse action' }));

    expect(curationAPI.reverseAction).not.toHaveBeenCalled();
    expect(screen.getByText('Reason must be at least 3 characters.')).toBeInTheDocument();
  });

  it.each([{}, { receipt_id: '34343434-3434-3434-3434-343434343434' }])(
    'reverses with the captured user reason and extra response fields %j',
    async (extraFields) => {
      const reversal = {
        ...curationMutationFixture(runId, { action_type: 'reverse_action', status: 'reversed' }),
        ...extraFields,
      };
      vi.mocked(curationAPI.reverseAction).mockResolvedValueOnce(reversal);
      const onRunDataChanged = vi.fn();
      renderPanel(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

      await userEvent.click(await screen.findByRole('button', { name: 'Reverse Mark suspect' }));
      const dialog = screen.getByRole('dialog', { name: 'Reverse curation action' });
      await userEvent.type(within(dialog).getByLabelText('Reason'), 'Entered on wrong row');
      await userEvent.click(within(dialog).getByRole('button', { name: 'Reverse action' }));

      expect(curationAPI.reverseAction).toHaveBeenCalledWith(
        curationAction.id,
        { reason: 'Entered on wrong row' },
        expect.any(String)
      );
      await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
      expect(ingestionsAPI.get).not.toHaveBeenCalled();
    }
  );

  describe('reversing a remap', () => {
    const jobId = '12121212-1212-1212-1212-121212121212';
    const remapAction = { ...curationAction, action_type: 'remap_metric' as const };

    beforeEach(() => {
      vi.mocked(curationAPI.listRunActions).mockResolvedValue({
        run_id: runId,
        total: 1,
        actions: [remapAction],
        limit: 50,
        offset: 0,
      });
      vi.mocked(curationAPI.reverseAction).mockResolvedValue({
        receipt_id: '34343434-3434-3434-3434-343434343434',
        operation: 'curation.reverse',
        idempotency_key: 'key',
        status_code: 202,
        committed_at: '2026-10-27T00:00:00Z',
        result: { kind: 'ingestion_job', id: jobId },
      });
    });

    async function reverseRemap() {
      const button = await screen.findByRole('button', { name: 'Reverse Remap metric' });
      await userEvent.click(button);
      const dialog = screen.getByRole('dialog', { name: 'Reverse curation action' });
      await userEvent.type(within(dialog).getByLabelText('Reason'), 'Wrong target metric');
      await userEvent.click(within(dialog).getByRole('button', { name: 'Reverse action' }));
      return button;
    }

    async function reverseWithJob(job: Record<string, unknown>) {
      getIngestion.mockResolvedValue({ id: jobId, ...job });
      const onRunDataChanged = vi.fn();
      renderPanel(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);
      await reverseRemap();
      return onRunDataChanged;
    }

    it('waits for the queued job and reports its revision once it completes', async () => {
      let finish: (job: unknown) => void = () => {};
      getIngestion.mockReturnValue(
        new Promise((resolve) => {
          finish = resolve;
        })
      );
      const onRunDataChanged = vi.fn();
      renderPanel(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

      const button = await reverseRemap();

      await waitFor(() =>
        expect(ingestionsAPI.get).toHaveBeenCalledWith(jobId, expect.any(Object))
      );
      expect(button).toBeDisabled();
      expect(onRunDataChanged).not.toHaveBeenCalled();
      finish({ id: jobId, status: 'completed', result: { data_revision: '9' } });

      await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('9'));
      expect(screen.getByText('Curation action reversed.')).toBeInTheDocument();
      expect(button).toBeEnabled();
    });

    it('reports a superseded job as replaced by a newer reprocess and refreshes the run', async () => {
      const onRunDataChanged = await reverseWithJob({ status: 'superseded', result: null });

      expect(await screen.findByText('Replaced by a newer reprocess.')).toBeInTheDocument();
      await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith(undefined));
      expect(curationAPI.listRunActions).toHaveBeenCalledTimes(2);
      expect(screen.queryByText('The reversal could not be completed.')).not.toBeInTheDocument();
    });

    it('shows the safe failure message and reloads history when the job is dead-lettered', async () => {
      const onRunDataChanged = await reverseWithJob({
        status: 'dead_letter',
        safe_error_message: 'Reprocessing after the metric change could not be completed.',
        curation_action_id: 'abababab-abab-abab-abab-abababababab',
      });

      expect(
        await screen.findByText('Reprocessing after the metric change could not be completed.')
      ).toBeInTheDocument();
      await waitFor(() => expect(curationAPI.listRunActions).toHaveBeenCalledTimes(2));
      expect(screen.queryByText('Curation action reversed.')).not.toBeInTheDocument();
      expect(onRunDataChanged).not.toHaveBeenCalled();
    });
  });

  it('shows stale-data banner after mutation succeeds but reload fails', async () => {
    const onRunDataChanged = vi.fn();
    vi.mocked(curationAPI.listRunActions)
      .mockResolvedValueOnce({
        run_id: runId,
        total: 0,
        actions: [],
        limit: 50,
        offset: 0,
      })
      .mockRejectedValueOnce(new Error('backend unavailable'));

    renderPanel(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
    await userEvent.click(screen.getByRole('option', { name: 'OD 600 (AU)' }));
    await userEvent.type(screen.getByLabelText('Reason'), 'Review point');
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(curationAPI.markSuspect).toHaveBeenCalledWith(
      expect.objectContaining({
        points: [{ data_source_id: sourceId, column_name: 'OD 600 (AU)', row_index: 0 }],
        reason: 'Review point',
      }),
      expect.any(String)
    );
    expect(await screen.findByText('Curation action applied.')).toBeInTheDocument();
    expect(await screen.findByText('Data may be stale; please refresh.')).toBeInTheDocument();
    expect(onRunDataChanged).not.toHaveBeenCalled();
  });

  it("shows the newly selected run's history after a run switch", async () => {
    const otherRunId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
    vi.mocked(curationAPI.listRunActions).mockImplementation(async (id: string) => ({
      run_id: id,
      total: 1,
      actions: [
        id === runId
          ? curationAction
          : {
              ...curationAction,
              id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
              action_type: 'mark_invalid',
            },
      ],
      limit: 50,
      offset: 0,
    }));
    const view = renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);
    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();

    view.rerender(<CurationPanel runId={otherRunId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark invalid' })).toBeInTheDocument();
    expect(screen.queryByRole('cell', { name: 'Mark suspect' })).not.toBeInTheDocument();
  });

  it('labels applied and reversed actions in the history table', async () => {
    vi.mocked(curationAPI.listRunActions).mockResolvedValue({
      run_id: runId,
      total: 2,
      actions: [
        curationAction,
        {
          ...curationAction,
          id: 'ffffffff-ffff-ffff-ffff-ffffffffffff',
          action_type: 'mark_invalid',
          status: 'reversed',
        },
      ],
      limit: 50,
      offset: 0,
    });
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    const appliedRow = (await screen.findByRole('cell', { name: 'Mark suspect' })).closest('tr')!;
    const reversedRow = screen.getByRole('cell', { name: 'Mark invalid' }).closest('tr')!;

    expect(within(appliedRow).getByText('Completed')).toBeInTheDocument();
    expect(within(reversedRow).getByText('Reversed')).toBeInTheDocument();
    expect(screen.queryByText('Unknown')).not.toBeInTheDocument();
  });

  it('lists the new action and reports the revision after a mutation', async () => {
    const onRunDataChanged = vi.fn();
    vi.mocked(curationAPI.listRunActions)
      .mockResolvedValueOnce({
        run_id: runId,
        total: 0,
        limit: 50,
        offset: 0,
        actions: [],
      })
      .mockResolvedValue({
        run_id: runId,
        total: 1,
        actions: [curationAction],
        limit: 50,
        offset: 0,
      });
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={onRunDataChanged} />);

    await waitFor(() =>
      expect(screen.getByText('No curation actions recorded for this run.')).toBeInTheDocument()
    );
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
    await userEvent.click(screen.getByRole('option', { name: 'OD 600 (AU)' }));
    await userEvent.type(screen.getByLabelText('Reason'), 'Review point');
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => expect(onRunDataChanged).toHaveBeenCalledWith('7'));
    expect(screen.getByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(
      screen.queryByText('No curation actions recorded for this run.')
    ).not.toBeInTheDocument();
  });

  it('disables every curation write for a viewer and says which role it needs', async () => {
    state.workspaceRole = 'viewer';
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    for (const name of ['Action', 'Metric']) {
      const select = screen.getByRole('combobox', { name });
      expect(select).toBeDisabled();
      // Radix opens on pointerdown unless its own `disabled` prop is set, which it marks here.
      expect(select).toHaveAttribute('data-disabled');
    }
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Edit value' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Reverse Mark suspect' })).toBeDisabled();
    const reason = 'Curating data quality needs the scientist role in this workspace.';
    expect(screen.getAllByTitle(reason)).toHaveLength(3);
    expect(screen.getByText(reason)).toBeInTheDocument();
  });

  it('reports a refused curation write with the role it needs', async () => {
    state.workspaceRole = null;
    vi.mocked(curationAPI.markSuspect).mockRejectedValue(
      new APIError(403, 'Forbidden', { detail: { code: 'workspace_permission_denied' } })
    );
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
    await userEvent.click(screen.getByRole('option', { name: 'OD 600 (AU)' }));
    await userEvent.type(screen.getByLabelText('Reason'), 'Review point');
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(
      await screen.findByText('Curating data quality needs the scientist role in this workspace.')
    ).toBeInTheDocument();
  });

  it('reads no measurements for a viewer', async () => {
    state.workspaceRole = 'viewer';
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(curationAPI.listRunCurationMetrics).not.toHaveBeenCalled();
    expect(curationAPI.listMetricMeasurements).not.toHaveBeenCalled();
  });

  it("reads only the chosen metric's rows in the window, and shows history meanwhile", async () => {
    vi.mocked(curationAPI.listMetricMeasurements).mockReturnValue(new Promise(() => {}));
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(curationAPI.listMetricMeasurements).not.toHaveBeenCalled();
    await userEvent.type(screen.getByLabelText('From (h)'), '1');
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
    await userEvent.click(screen.getByRole('option', { name: 'OD 600 (AU)' }));

    await waitFor(() =>
      expect(curationAPI.listMetricMeasurements).toHaveBeenCalledWith(runId, {
        measurementTypeId: metricId,
        startHours: 1,
        endHours: null,
      })
    );
    expect(screen.getByRole('cell', { name: 'Mark suspect' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  });

  it.each([
    ['suspect', '1.0 h · 12.5 AU · suspect'],
    ['provisional', '1.0 h · 12.5 AU · unknown quality'],
  ])('labels an edited measurement with quality %s', async (quality, label) => {
    vi.mocked(curationAPI.listMetricMeasurements).mockResolvedValue({
      measurements: [
        {
          data_source_id: sourceId,
          column_name: 'OD 600 (AU)',
          row_index: 0,
          measurement_type_id: metricId,
          unit: 'AU',
          time_hours: 1,
          value_numeric: 0.5,
          curated_value_numeric: 12.5,
          curated_quality: quality as StoredPoint['curated_quality'],
        },
      ],
    });
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    await userEvent.click(await screen.findByRole('combobox', { name: 'Metric' }));
    await userEvent.click(screen.getByRole('option', { name: 'OD 600 (AU)' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit value' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Edit value' }));
    await userEvent.click(screen.getByRole('combobox', { name: 'Measurement' }));

    expect(screen.getByRole('option', { name: label })).toBeInTheDocument();
  });

  it('pages history to the 51st action and lets it be reversed', async () => {
    const page = Array.from({ length: 50 }, (_, index) => ({
      ...curationAction,
      id: `dddddddd-dddd-dddd-dddd-${String(index).padStart(12, '0')}`,
    }));
    const oldest = curationMutationFixture(runId, {
      id: 'ffffffff-ffff-ffff-ffff-ffffffffffff',
      action_type: 'mark_invalid',
    });
    vi.mocked(curationAPI.listRunActions).mockImplementation(async (id, { limit, offset }) => ({
      run_id: id,
      total: 51,
      limit,
      offset,
      actions: offset === 0 ? page : [oldest],
    }));
    renderPanel(<CurationPanel runId={runId} onRunDataChanged={vi.fn()} />);

    expect(await screen.findAllByRole('cell', { name: 'Mark suspect' })).toHaveLength(50);
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Next/ }));

    expect(await screen.findByRole('cell', { name: 'Mark invalid' })).toBeInTheDocument();
    expect(curationAPI.listRunActions).toHaveBeenLastCalledWith(runId, { limit: 50, offset: 50 });
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reverse Mark invalid' })).toBeEnabled();
  });
});
