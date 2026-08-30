import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ExportBundleDialog } from '@/features/runs/components/export-bundle-dialog';
import { RunStatus } from '@/features/runs/types';
import { apiClient } from '@/lib/api/client';
import { APIError, NetworkError, TimeoutError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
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
  usePathname: () => `/runs/${runId}`,
  useRouter: () => ({ push: state.push, replace: state.replace }),
  useSearchParams: () => new URLSearchParams(''),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: state.get,
    // The run-detail hook reads conditionally; delegate to the `get` stub these tests drive.
    getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
      notModified: false as const,
      data: await state.get(id, config),
      etag: undefined,
    })),
    getEvents: state.getEvents,
    update: vi.fn(),
    archive: vi.fn(),
  },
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
    data_revision: '0',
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
      expect(state.getBlob).toHaveBeenCalledWith(`/runs/${runId}/export`, {
        // Asserted whole, not with objectContaining: the timeout and the retry cap are
        // as much of the contract as the params. A streamed bundle outlives the client's
        // 30s default, and the default three retries would rebuild the whole archive
        // three times behind one unchanging progress line.
        params: {
          // One string: the route declares a single value and parse_bundle_components
          // splits it; an array would reach it as repeated params.
          include: 'metadata,timeseries,assays,events,phases,sources,audit',
        },
        timeout: 120_000,
        retry: { times: 1 },
        // Carried so dismissing the dialog can cancel the request rather than orphan it.
        signal: expect.any(AbortSignal),
      })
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

    await waitFor(() =>
      expect(state.downloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'run-a-1234abcd.zip')
    );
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

  it('keeps every component ticked when the role resolves after mount', async () => {
    // Rendered directly so the role can change under a mounted dialog, which is the
    // ordering that used to leave an admin looking at an unticked Audit trail among six
    // ticked siblings: `offered` recomputes, a once-seeded selection does not.
    const user = userEvent.setup();
    const { rerender } = render(<ExportBundleDialog run={run()} workspaceRole={undefined} />);
    await user.click(screen.getByTestId('export-bundle-button'));
    expect(screen.queryByLabelText('Audit trail')).not.toBeInTheDocument();

    rerender(<ExportBundleDialog run={run()} workspaceRole="admin" />);

    expect(await screen.findByLabelText('Audit trail')).toBeChecked();
  });

  it('starts from the default selection again when reopened', async () => {
    const user = await openDialog();
    const dialog = within(await screen.findByRole('dialog'));
    await user.click(dialog.getByLabelText('Time series'));
    await user.click(dialog.getByRole('button', { name: 'Cancel' }));

    await user.click(await screen.findByTestId('export-bundle-button'));

    expect(within(await screen.findByRole('dialog')).getByLabelText('Time series')).toBeChecked();
  });

  it('refuses to save a zero-byte archive as a file', async () => {
    // A ZIP always carries an end-of-central-directory record; an empty 2xx is a failed
    // build that would otherwise land in Downloads under the server's own filename.
    state.getBlob.mockResolvedValue({ blob: new Blob([]), filename: 'run-a.zip' });
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() => expect(state.toastError).toHaveBeenCalled());
    expect(state.downloadBlob).not.toHaveBeenCalled();
  });

  it('explains a 403 rather than showing the status line', async () => {
    state.getBlob.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith(
        'Exporting this run needs access to its workspace.'
      )
    );
  });

  it('tells a non-admin the audit trail is withheld', async () => {
    state.role = 'scientist';
    await openDialog();

    expect(
      within(await screen.findByRole('dialog')).getByText(
        'The audit trail travels only for a workspace admin.'
      )
    ).toBeInTheDocument();
  });

  it.each([
    ['Escape', async (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Escape}')],
    [
      'the close button',
      async (user: ReturnType<typeof userEvent.setup>) =>
        user.click(screen.getByRole('button', { name: 'Close' })),
    ],
    [
      'Cancel',
      async (user: ReturnType<typeof userEvent.setup>) =>
        user.click(screen.getByRole('button', { name: 'Cancel' })),
    ],
  ])('cancels the download when dismissed with %s', async (_name, dismiss) => {
    // Dismissing cancels rather than being refused. Refusing would either let a file arrive
    // after the dialog was gone, or — since the body read sits outside the request timeout —
    // strand the dialog with no way out when a stream stalls. The close button is its own
    // case: it calls onOpenChange directly and bypasses the Radix handler props.
    let signal: AbortSignal | undefined;
    state.getBlob.mockImplementation((_endpoint: string, config: { signal?: AbortSignal }) => {
      signal = config.signal;
      return new Promise(() => {});
    });
    const user = await openDialog();
    await user.click(await screen.findByRole('button', { name: 'Download' }));
    await screen.findByRole('status');

    await dismiss(user);

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(signal?.aborted).toBe(true);
    expect(state.downloadBlob).not.toHaveBeenCalled();
    expect(state.toastError).not.toHaveBeenCalled();
  });

  it('closes once the archive has been handed over', async () => {
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() => expect(state.downloadBlob).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('says why Download is disabled with nothing ticked', async () => {
    const user = await openDialog();
    const dialog = within(await screen.findByRole('dialog'));

    for (const checkbox of dialog.getAllByRole('checkbox')) {
      await user.click(checkbox);
    }

    expect(dialog.getByText('Select at least one component to export.')).toBeInTheDocument();
  });

  it.each([
    [
      new APIError(500, 'Server Error', { detail: '<html>gateway</html>' }),
      'The server could not build the bundle. Try again shortly.',
    ],
    [
      new NetworkError('Network request failed'),
      'Could not reach the server. Check your connection and try again.',
    ],
    [
      new TimeoutError('Request timed out after 120000ms', 120_000),
      'The bundle took too long to build. Try exporting fewer components.',
    ],
  ])('turns %s into an actionable sentence', async (error, expected) => {
    // A 5xx body is read as text, so an unguarded gateway page would reach the toast whole;
    // and a dropped connection is not a slow build, so it must not suggest fewer components.
    state.getBlob.mockRejectedValue(error);
    const user = await openDialog();

    await user.click(await screen.findByRole('button', { name: 'Download' }));

    await waitFor(() => expect(state.toastError).toHaveBeenCalledWith(expected));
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
