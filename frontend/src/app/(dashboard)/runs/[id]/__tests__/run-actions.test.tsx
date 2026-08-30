import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import { APIError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
import type { RunDetail } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';

const runId = 'run-a';

const state = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  get: vi.fn(),
  getEvents: vi.fn(),
  update: vi.fn(),
  archive: vi.fn(),
  listAnalysisRuns: vi.fn(),
  derivedMetrics: vi.fn(),
  role: 'admin' as string | undefined,
  toastSuccess: vi.fn(),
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
    update: state.update,
    archive: state.archive,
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
vi.mock('sonner', () => ({
  toast: { success: state.toastSuccess, error: state.toastError },
}));

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    id: runId,
    name: 'Run A',
    description: 'The first run',
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    run_metadata: {},
    ...overrides,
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

async function openActionsMenu(): Promise<ReturnType<typeof userEvent.setup>> {
  const user = userEvent.setup();
  await user.click(await screen.findByTestId('run-actions-menu'));
  return user;
}

/** Open the overflow menu, swap it for the archive form and fill in the required reason. */
async function openArchiveForm(
  reason = 'Superseded by the _1004 re-run'
): Promise<ReturnType<typeof userEvent.setup>> {
  const user = await openActionsMenu();
  await user.click(await screen.findByRole('menuitem', { name: 'Archive run…' }));
  if (reason) await user.type(await screen.findByLabelText('Reason'), reason);
  return user;
}

beforeEach(() => {
  // Enforcement on is the only configuration where the role gate is meant to bite, so it
  // is what these cases run under. The dormant direction is pinned by its own case below.
  vi.stubEnv('NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED', 'true');
  state.role = 'admin';
  state.push.mockReset();
  state.update.mockReset();
  state.archive.mockReset();
  state.toastSuccess.mockReset();
  state.toastError.mockReset();
  state.get.mockResolvedValue(run());
  state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
  state.listAnalysisRuns.mockResolvedValue({ analysis_runs: [], total: 0, has_more: false });
  state.derivedMetrics.mockResolvedValue({ metrics: [], requested_quality_filter: ['good'] });
});

afterEach(() => vi.unstubAllEnvs());

describe('rename from run detail', () => {
  it('submits the trimmed body and shows the new title', async () => {
    state.update.mockResolvedValue(run({ name: 'Run A renamed' }));
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    const nameField = await screen.findByLabelText('Name');
    await user.clear(nameField);
    await user.type(nameField, '  Run A renamed  ');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(runId, {
        name: 'Run A renamed',
        description: 'The first run',
      })
    );
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A renamed');
  });

  it('clears a description with null rather than an empty string', async () => {
    // RunDetailSchema types description as `min(1) | null`, so "" is not a value the
    // response could carry back.
    state.update.mockResolvedValue(run({ description: null }));
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.clear(await screen.findByLabelText('Description'));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(runId, { name: 'Run A', description: null })
    );
  });

  it('refuses a blank name without calling the API', async () => {
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.clear(await screen.findByLabelText('Name'));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Name must not be blank.')).toBeInTheDocument();
    expect(state.update).not.toHaveBeenCalled();
  });

  it('does not blame permissions for a failure that is not a 403', async () => {
    // The permission sentence is mapped from the status alone. Widening that condition
    // would tell a user who already has the role to go ask for it.
    state.update.mockRejectedValue(new APIError(500, 'Server Error', { detail: 'boom' }));
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(state.toastError).toHaveBeenCalled());
    expect(state.toastError).not.toHaveBeenCalledWith(
      'Renaming a run needs the scientist role in this workspace.'
    );
  });

  it('explains a 403 rather than reporting a generic failure', async () => {
    state.update.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith(
        'Renaming a run needs the scientist role in this workspace.'
      )
    );
  });
});

describe('archive from run detail', () => {
  it('confirms first, then archives with the reason and leaves the run', async () => {
    state.archive.mockResolvedValue(null);
    renderPage();
    const user = await openArchiveForm();

    expect(state.archive).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() =>
      expect(state.archive).toHaveBeenCalledWith(runId, 'Superseded by the _1004 re-run')
    );
    expect(state.push).toHaveBeenCalledWith('/runs');
  });

  it('refuses to archive without a reason', async () => {
    renderPage();
    const user = await openArchiveForm('');

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    expect(await screen.findByText('A reason is required.')).toBeInTheDocument();
    expect(state.archive).not.toHaveBeenCalled();
  });

  it('says the run stays reachable', async () => {
    renderPage();
    await openArchiveForm('');

    expect(
      screen.getByText(/It stays in Compare and exports until it is restored/)
    ).toBeInTheDocument();
  });

  it('names the run it is about to archive', async () => {
    renderPage();
    await openArchiveForm('');

    expect(screen.getByText('Archive run Run A?')).toBeInTheDocument();
  });

  it('keeps the form usable inside the menu', async () => {
    // Radix menu content prevents Tab and feeds every character to its own typeahead. The
    // form stops keydown before it reaches the menu root, so what is typed lands in the
    // field rather than moving focus.
    renderPage();
    await openArchiveForm('Probe drift');

    expect(await screen.findByLabelText('Reason')).toHaveValue('Probe drift');
  });

  it('stays on the run when the archive fails', async () => {
    state.archive.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    renderPage();
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith(
        'Archiving a run needs the admin role in this workspace.'
      )
    );
    expect(state.push).not.toHaveBeenCalledWith('/runs');
  });
});

describe('restore banner', () => {
  it('is absent for a live run', async () => {
    renderPage();

    await screen.findByTestId('run-detail-title');
    expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument();
  });

  it('keeps the banner and reports the reason when a restore fails', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    state.update.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    renderPage();
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore as completed' }));

    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith(
        'Restoring a run needs the scientist role in this workspace.'
      )
    );
    expect(screen.getByTestId('run-archived-banner')).toBeInTheDocument();
    expect(state.toastSuccess).not.toHaveBeenCalled();
  });

  it('disables restore for a viewer and says why', async () => {
    // Scientist, not admin: restoring is an ordinary PATCH. Gating it at admin would lock
    // scientists out of the only route back from the archive.
    state.role = 'viewer';
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    renderPage();

    await screen.findByTestId('run-archived-banner');
    expect(screen.getByRole('button', { name: 'Restore as completed' })).toBeDisabled();
    expect(
      screen.getByText('Restoring a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
  });

  it('restores an archived run to completed', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    state.update.mockResolvedValue(run({ status: RunStatus.COMPLETED }));
    renderPage();
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore as completed' }));

    await waitFor(() => expect(state.update).toHaveBeenCalledWith(runId, { status: 'completed' }));
    await waitFor(() =>
      expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument()
    );
  });
});

describe('role gating', () => {
  it('disables rename for a viewer and says why, and offers no archive at all', async () => {
    state.role = 'viewer';
    renderPage();
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(
      screen.getByText('Renaming a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
    // Absent, not disabled: a viewer has no route to the admin role from this menu, so a
    // permanently greyed row would only ever report a fact about someone else's account.
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
    expect(
      screen.queryByText('Archiving a run needs the admin role in this workspace.')
    ).not.toBeInTheDocument();
  });

  it('leaves rename open to a scientist and archive out of the menu', async () => {
    state.role = 'scientist';
    renderPage();
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
  });

  it('permits both while enforcement is off, whatever the role says', async () => {
    // The server returns the principal unchecked with the flag off, so a client gate
    // there would block a write the API accepts.
    vi.stubEnv('NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED', 'false');
    state.role = 'viewer';
    renderPage();
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(screen.getByRole('menuitem', { name: 'Archive run…' })).toBeInTheDocument();
  });
});
