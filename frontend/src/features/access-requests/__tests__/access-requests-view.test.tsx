import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { type TestUser } from '@/__tests__/test-auth';
import { toast } from '@/__tests__/toast-mock';
import { type AccessRequest } from '@/lib/api/endpoints/access-requests';
import AccessRequestsView from '../access-requests-view';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const pending: AccessRequest = {
  id: '11111111-1111-1111-1111-111111111111',
  email: 'new@example.com',
  display_name: 'New Person',
  organization: 'Acme Bio',
  reason: 'Compare runs',
  status: 'pending',
  created_at: '2026-08-23T10:00:00Z',
  decided_at: null,
  decided_by_user_id: null,
  user_id: null,
};

const approved: AccessRequest = {
  ...pending,
  id: '22222222-2222-2222-2222-222222222222',
  email: 'done@example.com',
  display_name: 'Done Person',
  status: 'approved',
  decided_at: '2026-08-23T11:00:00Z',
  user_id: '33333333-3333-3333-3333-333333333333',
};

const ADMIN: TestUser = { principal: { platform_roles: ['admin'] } };

let api: ReturnType<typeof stubApiFetch>;

const renderView = (auth = ADMIN) =>
  render(<AccessRequestsView />, { wrapper: testQueryWrapper(undefined, auth) });

describe('AccessRequestsView', () => {
  beforeEach(() => {
    api = stubApiFetch();
    api.on('get', '/api/access-requests', ({ query }) => {
      const status = query.get('status');
      return {
        requests: status === 'approved' ? [approved] : status === 'pending' ? [pending] : [],
        total: 1,
      };
    });
  });

  it('refuses non-admins without calling the API', () => {
    renderView({ principal: { platform_roles: [] } });

    expect(screen.getByText('Platform administrators only')).toBeInTheDocument();
    expect(api.requests).toEqual([]);
  });

  it('shows a failed list read and lists the requests on retry', async () => {
    api.on(
      'get',
      '/api/access-requests',
      inTurn(new Response(null, { status: 503 }), { requests: [pending], total: 1 })
    );
    renderView();
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('New Person')).toBeInTheDocument();
  });

  it('shows an unknown request status without decision actions', async () => {
    api.on('get', '/api/access-requests', {
      requests: [{ ...pending, status: 'under_review' as AccessRequest['status'] }],
      total: 1,
    });

    renderView();

    const row = await screen.findByRole('row', { name: /New Person/ });
    expect(within(row).getByText('Unknown status')).toBeInTheDocument();
    expect(within(row).queryByRole('button')).toBeNull();
  });

  it('lists pending requests and approves one, then shows the invite link', async () => {
    api.on('post', '/api/access-requests/{request_id}/approve', {
      request: { ...pending, status: 'approved', user_id: approved.user_id },
      user: {
        id: approved.user_id as string,
        email: pending.email,
        display_name: pending.display_name,
        is_active: true,
        platform_roles: [],
        memberships: [],
      },
      invite_url: 'https://beta.fermplot.com/invite/accept?token=abc',
      invite_expires_at: '2026-08-30T10:00:00Z',
    });
    const user = userEvent.setup();
    renderView();

    expect(await screen.findByText('New Person')).toBeInTheDocument();
    expect(screen.getByText('Acme Bio')).toBeInTheDocument();
    expect(screen.getByText('Compare runs')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Approve' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Workspace name')).toHaveValue('Acme Bio');
    expect(within(dialog).getByLabelText(/Add to the example workspace/)).toBeChecked();
    expect(within(dialog).getByLabelText(/Also grant platform admin/)).not.toBeChecked();

    await user.click(within(dialog).getByLabelText(/Also grant platform admin/));
    await user.click(within(dialog).getByRole('button', { name: 'Approve and create account' }));

    expect(await screen.findByLabelText('Invite link')).toHaveValue(
      'https://beta.fermplot.com/invite/accept?token=abc'
    );
    const sent = api.lastRequest('post', '/api/access-requests/{request_id}/approve');
    expect(sent.pathParams).toEqual({ request_id: pending.id });
    expect(sent.body).toEqual({
      workspace_name: 'Acme Bio',
      grant_demo_workspace: true,
      platform_admin: true,
    });
    expect(sent.headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(screen.getByText(/forward this link if it doesn't arrive/i)).toBeInTheDocument();
  });

  it('closes the approve dialog on a 409 and refreshes the list', async () => {
    api.on(
      'post',
      '/api/access-requests/{request_id}/approve',
      refusal(409, { code: 'access_request_not_pending' })
    );
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    const listed = api.requestsTo('get', '/api/access-requests').length;
    await user.click(screen.getByRole('button', { name: 'Approve' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Approve and create account' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByRole('alert')).toHaveTextContent('That request was already decided.');
    expect(api.requestsTo('get', '/api/access-requests').length).toBeGreaterThan(listed);
  });

  it('declines after confirmation', async () => {
    api.on('post', '/api/access-requests/{request_id}/decline', {
      request: { ...pending, status: 'declined' },
    });
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    await user.click(screen.getByRole('button', { name: 'Decline' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Decline' }));

    await waitFor(() =>
      expect(
        api.lastRequest('post', '/api/access-requests/{request_id}/decline').pathParams
      ).toEqual({ request_id: pending.id })
    );
  });

  it('re-issues an invite from the approved tab', async () => {
    api.on('post', '/api/users/{user_id}/invite', {
      invite_url: 'https://beta.fermplot.com/invite/accept?token=fresh',
      invite_expires_at: '2026-08-30T10:00:00Z',
    });
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    await user.click(screen.getByRole('tab', { name: 'Approved' }));
    await screen.findByText('Done Person');
    await user.click(screen.getByRole('button', { name: 'Resend invite' }));

    expect(await screen.findByLabelText('Invite link')).toHaveValue(
      'https://beta.fermplot.com/invite/accept?token=fresh'
    );
    expect(api.lastRequest('post', '/api/users/{user_id}/invite').pathParams).toEqual({
      user_id: approved.user_id,
    });
  });

  it('points an account that already has a password at a reset', async () => {
    api.on('post', '/api/users/{user_id}/invite', refusal(409, { code: 'user_has_password' }));
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    await user.click(screen.getByRole('tab', { name: 'Approved' }));
    await screen.findByText('Done Person');
    await user.click(screen.getByRole('button', { name: 'Resend invite' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'That account already has a password. Ask them to reset it from the sign-in page.'
      )
    );
  });
});
