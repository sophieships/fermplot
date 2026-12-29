import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/__tests__/test-utils';
import {
  type AuditLogEntry,
  workspaceAuditLogsAPI,
} from '@/lib/api/endpoints/workspace-audit-logs';
import { APIError } from '@/lib/api/errors';
import { downloadFile } from '@/lib/download';
import { WorkspaceAuditLogView } from '../workspace-audit-log-view';

const access = vi.hoisted(() => ({
  role: 'admin',
  scopeKey: 'person:workspace-1',
  isSwitching: false,
}));

vi.mock(
  '@/lib/api/endpoints/workspace-audit-logs',
  () =>
    ({
      workspaceAuditLogsAPI: { list: vi.fn(), exportCsv: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/workspace-audit-logs')>
);

vi.mock('@/lib/download', () => ({ downloadFile: vi.fn() }));

const signedInAs = () => ({
  scopeKey: access.scopeKey,
  isSwitching: access.isSwitching,
  role: access.role,
  workspaceId: 'w-1',
  workspaceName: 'Upstream',
});

const updateEntry: AuditLogEntry = {
  id: 101,
  event_time: '2026-09-12T10:15:00Z',
  actor: 'alice@lab.org',
  action: 'update',
  target_type: 'run',
  target_id: 'aaaaaaaa-1111-4222-8333-444444444444',
  workspace_id: 'w-1',
  request_id: 'req-abc-101',
  ip_address: '198.51.100.5',
  user_agent: 'fermplot-test',
  before_json: { name: 'Run A', status: 'draft' },
  after_json: { name: 'Run A', status: 'running' },
  change_reason: 'recalibration',
  change_reason_note: 'Recalibrated pH probe after drift',
};

const createEntry: AuditLogEntry = {
  id: 102,
  event_time: '2026-09-11T08:00:00Z',
  actor: 'bob@lab.org',
  action: 'create',
  target_type: 'delegated_credential',
  target_id: 'cred-9',
  workspace_id: 'w-1',
  request_id: null,
  ip_address: null,
  user_agent: null,
  before_json: null,
  after_json: { name: 'Nightly sync' },
  change_reason: null,
  change_reason_note: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  access.role = 'admin';
  access.scopeKey = 'person:workspace-1';
  access.isSwitching = false;
  vi.mocked(workspaceAuditLogsAPI.list).mockResolvedValue({
    total: 2,
    has_more: false,
    logs: [updateEntry, createEntry],
  });
});

describe('WorkspaceAuditLogView', () => {
  it.each(['scientist', 'technician', 'viewer'])(
    'guards the view for non-admin role %s without querying the API',
    async (role) => {
      access.role = role;
      await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });

      expect(
        screen.getByText('Only an admin of this workspace can view or export workspace audit logs.')
      ).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Export CSV' })).toBeNull();
      expect(screen.queryByLabelText('Actor')).toBeNull();
      expect(workspaceAuditLogsAPI.list).not.toHaveBeenCalled();
    }
  );

  it('renders audit rows with time, actor, action, target, change reason, and request ID', async () => {
    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });

    const updateRow = await screen.findByRole('row', { name: /alice@lab\.org/ });
    expect(updateRow).toHaveTextContent('Update');
    expect(updateRow).toHaveTextContent('Run');
    expect(updateRow).toHaveTextContent('aaaaaaaa-1111-4222-8333-444444444444');
    expect(updateRow).toHaveTextContent('Recalibration');
    expect(updateRow).toHaveTextContent('Recalibrated pH probe after drift');
    expect(updateRow).toHaveTextContent('req-abc-101');

    const createRow = screen.getByRole('row', { name: /bob@lab\.org/ });
    expect(createRow).toHaveTextContent('Create');
    expect(createRow).toHaveTextContent('Delegated credential');
    expect(createRow).toHaveTextContent('cred-9');
    expect(createRow).toHaveTextContent('—');
  });

  it('expands and collapses before/after JSON snapshots for a row', async () => {
    const user = userEvent.setup();
    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });

    await screen.findByRole('row', { name: /alice@lab\.org/ });
    const expandUpdate = screen.getByRole('button', { name: 'Expand snapshot for event 101' });
    expect(expandUpdate).toHaveAttribute('aria-expanded', 'false');

    await user.click(expandUpdate);

    expect(screen.getByRole('button', { name: 'Collapse snapshot for event 101' })).toHaveAttribute(
      'aria-expanded',
      'true'
    );
    expect(screen.getByText(/"status": "draft"/)).toBeInTheDocument();
    expect(screen.getByText(/"status": "running"/)).toBeInTheDocument();
    expect(screen.getByText('198.51.100.5')).toBeInTheDocument();
    expect(screen.getByText('fermplot-test')).toBeInTheDocument();
    expect(screen.getByText('Change reason:')).toBeInTheDocument();
    expect(screen.getByText('Reason note:')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Collapse snapshot for event 101' }));
    expect(screen.queryByText(/"status": "draft"/)).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Expand snapshot for event 102' }));
    expect(screen.getByText('None')).toBeInTheDocument();
    expect(screen.getByText(/"name": "Nightly sync"/)).toBeInTheDocument();
  });

  it('applies actor, action, target type, target ID, change reason, and date filters and clears them', async () => {
    const user = userEvent.setup();
    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    await user.type(screen.getByLabelText('Actor'), 'alice@lab.org');
    await user.selectOptions(screen.getByLabelText('Action'), 'update');
    await user.selectOptions(screen.getByLabelText('Target type'), 'run');
    await user.type(screen.getByLabelText('Target ID'), 'run-77');
    await user.selectOptions(screen.getByLabelText('Change reason'), 'recalibration');
    await user.type(screen.getByLabelText('From date'), '2026-09-01');
    await user.type(screen.getByLabelText('To date'), '2026-09-30');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));

    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        {
          actor: 'alice@lab.org',
          action: 'update',
          target_type: 'run',
          target_id: 'run-77',
          change_reason: 'recalibration',
          from_date: '2026-09-01T00:00:00Z',
          to_date: '2026-09-30T23:59:59.999Z',
          limit: 50,
          offset: 0,
        },
        expect.anything()
      )
    );

    await user.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        { limit: 50, offset: 0 },
        expect.anything()
      )
    );
  });

  it('refuses an inverted date range before sending a request', async () => {
    const user = userEvent.setup();
    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });
    await screen.findByRole('row', { name: /alice@lab\.org/ });
    const callsBefore = vi.mocked(workspaceAuditLogsAPI.list).mock.calls.length;

    await user.type(screen.getByLabelText('From date'), '2026-09-20');
    await user.type(screen.getByLabelText('To date'), '2026-09-10');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));

    expect(screen.getByText('From date must be on or before to date.')).toBeInTheDocument();
    expect(workspaceAuditLogsAPI.list).toHaveBeenCalledTimes(callsBefore);
  });

  it('paginates with limit, offset, total, and has_more and resets offset when filters change', async () => {
    const user = userEvent.setup();
    vi.mocked(workspaceAuditLogsAPI.list).mockResolvedValueOnce({
      total: 120,
      has_more: true,
      logs: [updateEntry],
    });

    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    const pagination = screen.getByRole('navigation', { name: 'Audit log pages' });
    expect(pagination).toHaveTextContent('Page 1 of 3');
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled();

    vi.mocked(workspaceAuditLogsAPI.list).mockResolvedValueOnce({
      total: 120,
      has_more: true,
      logs: [createEntry],
    });
    await user.click(screen.getByRole('button', { name: 'Next' }));

    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        { limit: 50, offset: 50 },
        expect.anything()
      )
    );
    await waitFor(() =>
      expect(screen.getByRole('navigation', { name: 'Audit log pages' })).toHaveTextContent(
        'Page 2 of 3'
      )
    );
    expect(screen.getByRole('button', { name: 'Previous' })).toBeEnabled();

    vi.mocked(workspaceAuditLogsAPI.list).mockResolvedValueOnce({
      total: 120,
      has_more: false,
      logs: [createEntry],
    });
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        { limit: 50, offset: 100 },
        expect.anything()
      )
    );
    await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled());

    vi.mocked(workspaceAuditLogsAPI.list).mockResolvedValueOnce({
      total: 120,
      has_more: true,
      logs: [createEntry],
    });
    await user.click(screen.getByRole('button', { name: 'Previous' }));
    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        { limit: 50, offset: 50 },
        expect.anything()
      )
    );

    await user.selectOptions(screen.getByLabelText('Rows per page'), '25');
    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        { limit: 25, offset: 0 },
        expect.anything()
      )
    );

    await user.type(screen.getByLabelText('Actor'), 'bob@lab.org');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        { actor: 'bob@lab.org', limit: 25, offset: 0 },
        expect.anything()
      )
    );
  });

  it('exports CSV with active filters and downloads the returned file', async () => {
    const user = userEvent.setup();
    const blob = new Blob(['id,actor\n101,alice@lab.org\n'], { type: 'text/csv' });
    vi.mocked(workspaceAuditLogsAPI.exportCsv).mockResolvedValue({
      blob,
      filename: 'workspace_audit_logs.csv',
    });

    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    await user.selectOptions(screen.getByLabelText('Action'), 'export');
    await user.selectOptions(screen.getByLabelText('Target type'), 'workspace');
    await user.type(screen.getByLabelText('From date'), '2026-09-01');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() =>
      expect(workspaceAuditLogsAPI.list).toHaveBeenLastCalledWith(
        {
          action: 'export',
          target_type: 'workspace',
          from_date: '2026-09-01T00:00:00Z',
          limit: 50,
          offset: 0,
        },
        expect.anything()
      )
    );

    await user.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() =>
      expect(workspaceAuditLogsAPI.exportCsv).toHaveBeenCalledWith(
        {
          action: 'export',
          target_type: 'workspace',
          from_date: '2026-09-01T00:00:00Z',
        },
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      )
    );
    expect(downloadFile).toHaveBeenCalledWith(blob, 'workspace_audit_logs.csv');
  });

  it('surfaces CSV export failures cleanly', async () => {
    const user = userEvent.setup();
    vi.mocked(workspaceAuditLogsAPI.exportCsv).mockRejectedValueOnce(
      new APIError(429, 'Too Many Requests')
    );

    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    await user.click(screen.getByRole('button', { name: 'Export CSV' }));

    expect(
      await screen.findByText('Too many requests. Wait before trying again.')
    ).toBeInTheDocument();
    expect(downloadFile).not.toHaveBeenCalled();
  });

  it('shows LoadError on read failure and retries cleanly', async () => {
    vi.mocked(workspaceAuditLogsAPI.list).mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });

    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByText('No audit events match the active filters.')).toBeNull();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('row', { name: /alice@lab\.org/ })).toBeInTheDocument();
  });

  it('keeps requests closed during a workspace switch', async () => {
    access.isSwitching = true;
    await renderWithProviders(<WorkspaceAuditLogView />, { auth: signedInAs });
    expect(screen.getByText('Loading audit log…')).toBeInTheDocument();
    expect(workspaceAuditLogsAPI.list).not.toHaveBeenCalled();
  });
});
