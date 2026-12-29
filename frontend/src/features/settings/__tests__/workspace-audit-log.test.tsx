import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { deferredReply, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import type { AuditLogEntry } from '@/lib/api/endpoints/workspace-audit-logs';
import { WorkspaceAuditLogView } from '../workspace-audit-log-view';

const LOGS = '/api/workspace-audit-logs';

let api: ReturnType<typeof stubApiFetch>;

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

const page = (logs: AuditLogEntry[], total = logs.length, has_more = false) => ({
  logs,
  total,
  has_more,
});
const lastQuery = () => Object.fromEntries(api.lastRequest('get', LOGS).query);

const openView = (auth: TestUser = {}) =>
  renderApp(<WorkspaceAuditLogView />, {
    auth: { role: 'admin', workspaceId: 'w-1', workspaceName: 'Upstream', ...auth },
  });

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', LOGS, page([updateEntry, createEntry]));
});

describe('WorkspaceAuditLogView', () => {
  it.each(['scientist', 'technician', 'viewer'] as const)(
    'guards the view for non-admin role %s without querying the API',
    async (role) => {
      await openView({ role });

      expect(
        screen.getByText('Only an admin of this workspace can view or export workspace audit logs.')
      ).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Export CSV' })).toBeNull();
      expect(screen.queryByLabelText('Actor')).toBeNull();
      expect(api.requestsTo('get', LOGS)).toEqual([]);
    }
  );

  it('renders audit rows with time, actor, action, target, change reason, and request ID', async () => {
    await openView();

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
    await openView();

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
    await openView();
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
      expect(lastQuery()).toEqual({
        actor: 'alice@lab.org',
        action: 'update',
        target_type: 'run',
        target_id: 'run-77',
        change_reason: 'recalibration',
        from_date: '2026-09-01T00:00:00Z',
        to_date: '2026-09-30T23:59:59.999Z',
        limit: '50',
        offset: '0',
      })
    );

    await user.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(lastQuery()).toEqual({ limit: '50', offset: '0' }));
  });

  it('refuses an inverted date range before sending a request', async () => {
    const user = userEvent.setup();
    await openView();
    await screen.findByRole('row', { name: /alice@lab\.org/ });
    const readsBefore = api.requestsTo('get', LOGS).length;

    await user.type(screen.getByLabelText('From date'), '2026-09-20');
    await user.type(screen.getByLabelText('To date'), '2026-09-10');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));

    expect(screen.getByText('From date must be on or before to date.')).toBeInTheDocument();
    expect(api.requestsTo('get', LOGS)).toHaveLength(readsBefore);
  });

  it('paginates with limit, offset, total, and has_more and resets offset when filters change', async () => {
    const user = userEvent.setup();
    api.on('get', LOGS, ({ query }) => {
      const offset = Number(query.get('offset'));
      return page([offset ? createEntry : updateEntry], 120, offset < 100);
    });

    await openView();
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    const pagination = screen.getByRole('navigation', { name: 'Audit log pages' });
    expect(pagination).toHaveTextContent('Page 1 of 3');
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: 'Next' }));

    await waitFor(() => expect(lastQuery()).toEqual({ limit: '50', offset: '50' }));
    await waitFor(() =>
      expect(screen.getByRole('navigation', { name: 'Audit log pages' })).toHaveTextContent(
        'Page 2 of 3'
      )
    );
    expect(screen.getByRole('button', { name: 'Previous' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(lastQuery()).toEqual({ limit: '50', offset: '100' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled());

    await user.click(screen.getByRole('button', { name: 'Previous' }));
    await waitFor(() => expect(lastQuery()).toEqual({ limit: '50', offset: '50' }));

    await user.selectOptions(screen.getByLabelText('Rows per page'), '25');
    await waitFor(() => expect(lastQuery()).toEqual({ limit: '25', offset: '0' }));

    await user.type(screen.getByLabelText('Actor'), 'bob@lab.org');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() =>
      expect(lastQuery()).toEqual({ actor: 'bob@lab.org', limit: '25', offset: '0' })
    );
  });

  it('exports CSV with active filters and downloads the returned file', async () => {
    const user = userEvent.setup();
    const csv = 'id,actor\n101,alice@lab.org\n';
    const saved: { blob: Blob; name: string }[] = [];
    const createObjectURL = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:export');
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement
    ) {
      saved.push({ blob: createObjectURL.mock.lastCall?.[0] as Blob, name: this.download });
    });
    onTestFinished(() => {
      createObjectURL.mockRestore();
      click.mockRestore();
    });
    api.on('get', LOGS, ({ query }) =>
      query.get('format') === 'csv'
        ? new Response(csv, {
            headers: {
              'Content-Type': 'text/csv',
              'Content-Disposition': 'attachment; filename="workspace_audit_logs.csv"',
            },
          })
        : page([updateEntry, createEntry])
    );

    await openView();
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    await user.selectOptions(screen.getByLabelText('Action'), 'export');
    await user.selectOptions(screen.getByLabelText('Target type'), 'workspace');
    await user.type(screen.getByLabelText('From date'), '2026-09-01');
    await user.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() =>
      expect(lastQuery()).toEqual({
        action: 'export',
        target_type: 'workspace',
        from_date: '2026-09-01T00:00:00Z',
        limit: '50',
        offset: '0',
      })
    );

    await user.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(lastQuery()).toEqual({
      action: 'export',
      target_type: 'workspace',
      from_date: '2026-09-01T00:00:00Z',
      format: 'csv',
    });
    expect(saved[0].name).toBe('workspace_audit_logs.csv');
    expect(await saved[0].blob.text()).toBe(csv);
  });

  it('cancels an export still running when the view closes', async () => {
    api.on('get', LOGS, ({ query }) =>
      query.get('format') === 'csv' ? deferredReply<never>().promise : page([updateEntry])
    );
    const { unmount } = await openView();
    await screen.findByRole('row', { name: /alice@lab\.org/ });
    await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));
    await waitFor(() => expect(lastQuery()).toEqual({ format: 'csv' }));
    const { signal } = api.lastRequest('get', LOGS);
    expect(signal?.aborted).toBe(false);

    unmount();
    expect(signal?.aborted).toBe(true);
  });

  it('surfaces CSV export failures cleanly', async () => {
    const user = userEvent.setup();
    api.on('get', LOGS, ({ query }) =>
      query.get('format') === 'csv' ? refusal(429, 'Too Many Requests') : page([updateEntry])
    );

    await openView();
    await screen.findByRole('row', { name: /alice@lab\.org/ });

    await user.click(screen.getByRole('button', { name: 'Export CSV' }));

    expect(
      await screen.findByText('Too many requests. Wait before trying again.')
    ).toBeInTheDocument();
  });

  it('shows LoadError on read failure and retries cleanly', async () => {
    api.on('get', LOGS, inTurn(new Response(null, { status: 503 }), page([updateEntry])));
    await openView();

    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByText('No audit events match the active filters.')).toBeNull();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('row', { name: /alice@lab\.org/ })).toBeInTheDocument();
  });

  it('keeps requests closed during a workspace switch', async () => {
    await openView({ isSwitching: true });
    expect(screen.getByText('Loading audit log…')).toBeInTheDocument();
    expect(api.requestsTo('get', LOGS)).toEqual([]);
  });
});
