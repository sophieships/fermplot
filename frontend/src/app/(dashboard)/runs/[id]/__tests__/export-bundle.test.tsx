import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import { apiClient } from '@/lib/api/client';
import { APIError } from '@/lib/api/errors';
import type { RunDetail } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';

const runId = 'run-a';

const state = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  get: vi.fn(),
  getEvents: vi.fn(),
  getBlob: vi.fn(),
  listAnalysisRuns: vi.fn(),
  derivedMetrics: vi.fn(),
  downloadBlob: vi.fn(),
  role: 'admin' as string | undefined,
  toastError: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: runId }),
  useRouter: () => ({ push: state.push, replace: state.replace }),
  useSearchParams: () => new URLSearchParams(''),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { get: state.get, getEvents: state.getEvents, update: vi.fn(), archive: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: {
    list: state.listAnalysisRuns,
    derivedMetrics: state.derivedMetrics,
    create: vi.fn(),
    recompute: vi.fn(),
  },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: state.role } },
  }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: state.toastError } }));
vi.mock('@/features/runs/lib/export', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/runs/lib/export')>()),
  downloadBlob: state.downloadBlob,
}));

function run(): RunDetail {
  return {
    id: runId,
    name: 'Run A',
    status: RunStatus.COMPLETED,
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    run_metadata: {},
  };
}

function renderPage(): RenderResult {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<RunDetailPage />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

async function openDialog() {
  const user = userEvent.setup();
  renderPage();
  await user.click(await screen.findByTestId('export-bundle-button'));
  return user;
}

beforeEach(() => {
  state.role = 'admin';
  state.getBlob.mockReset();
  vi.spyOn(apiClient, 'getBlob').mockImplementation(state.getBlob);
  state.downloadBlob.mockReset();
  state.toastError.mockReset();
  state.get.mockResolvedValue(run());
  state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
  state.listAnalysisRuns.mockResolvedValue({ analysis_runs: [], total: 0, has_more: false });
  state.derivedMetrics.mockResolvedValue({ metrics: [], requested_quality_filter: ['good'] });
  state.getBlob.mockResolvedValue({
    blob: new Blob(['PK'], { type: 'application/zip' }),
    filename: 'run-a-1234abcd.zip',
  });
});

describe('export bundle dialog', () => {
  it('sends every component as one comma-separated include value', async () => {
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() =>
      expect(state.getBlob).toHaveBeenCalledWith(
        `/runs/${runId}/export`,
        expect.objectContaining({
          // One string: the route splits a single value (runs.py:1440-1443), and an array
          // would reach it as repeated params.
          params: {
            include: 'metadata,timeseries,assays,events,phases,sources,audit',
          },
        })
      )
    );
  });

  it('drops the components the user unticked, keeping the server order', async () => {
    const user = await openDialog();

    await user.click(await screen.findByLabelText('Time series'));
    await user.click(screen.getByLabelText('Original files'));
    await user.click(screen.getByRole('button', { name: 'Download' }));

    await waitFor(() =>
      expect(state.getBlob).toHaveBeenCalledWith(
        `/runs/${runId}/export`,
        expect.objectContaining({
          params: { include: 'metadata,assays,events,phases,audit' },
        })
      )
    );
  });

  it('hands the archive to the browser under the name the server chose', async () => {
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() => expect(state.downloadBlob).toHaveBeenCalledTimes(1));
    expect(state.downloadBlob.mock.calls[0][1]).toBe('run-a-1234abcd.zip');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('refuses to request an empty bundle', async () => {
    const user = await openDialog();
    // Scoped to the dialog: "Events" is also a tab on the page behind it. An empty
    // `include` would reach the route as one blank token and come back a 422.
    const dialog = within(await screen.findByRole('dialog'));

    for (const checkbox of dialog.getAllByRole('checkbox')) {
      await user.click(checkbox);
    }

    expect(dialog.getByRole('button', { name: 'Download' })).toBeDisabled();
    expect(state.getBlob).not.toHaveBeenCalled();
  });

  it('hides the audit component from a non-admin', async () => {
    // Courtesy only: the server withholds audit.jsonl from a non-admin regardless
    // (run_export.py:334-343), so offering it would promise a member that never arrives.
    state.role = 'scientist';
    const user = await openDialog();

    expect(await screen.findByLabelText('Time series')).toBeInTheDocument();
    expect(screen.queryByLabelText('Audit trail')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Download' }));
    await waitFor(() =>
      expect(state.getBlob).toHaveBeenCalledWith(
        `/runs/${runId}/export`,
        expect.objectContaining({
          params: { include: 'metadata,timeseries,assays,events,phases,sources' },
        })
      )
    );
  });

  it('reports a rejected download instead of saving an error page', async () => {
    state.getBlob.mockRejectedValue(new APIError(403, 'Forbidden', { detail: 'nope' }));
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() => expect(state.toastError).toHaveBeenCalled());
    expect(state.downloadBlob).not.toHaveBeenCalled();
  });

  it('says the bundle is building while it streams', async () => {
    let release: (value: { blob: Blob; filename: string | null }) => void = () => {};
    state.getBlob.mockReturnValue(
      new Promise((resolve) => {
        release = resolve;
      })
    );
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    // Indeterminate: the response streams, so there is no total to show a percentage of.
    expect(await screen.findByRole('status')).toHaveTextContent('Building the bundle');
    expect(screen.getByRole('button', { name: 'Preparing…' })).toBeDisabled();

    release({ blob: new Blob(['PK']), filename: 'run-a.zip' });
    await waitFor(() => expect(state.downloadBlob).toHaveBeenCalled());
  });
});
