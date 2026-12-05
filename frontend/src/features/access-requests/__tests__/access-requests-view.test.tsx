import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { toast } from '@/__tests__/toast-mock';
import { type AccessRequest, accessRequestsAPI } from '@/lib/api/endpoints/access-requests';
import { usersAPI } from '@/lib/api/endpoints/users';
import { APIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import AccessRequestsView from '../access-requests-view';

vi.mock(
  '@/lib/api/endpoints/access-requests',
  () =>
    ({
      accessRequestsAPI: { list: vi.fn(), approve: vi.fn(), decline: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/access-requests')>
);

vi.mock(
  '@/lib/api/endpoints/users',
  () =>
    ({
      usersAPI: { invite: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/users')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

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

function currentUser(platformRoles: string[], isLoading = false) {
  return {
    principal: { platform_roles: platformRoles },
    isLoading,
  } as unknown as ReturnType<typeof useCurrentUser>;
}

function renderView() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AccessRequestsView />
    </QueryClientProvider>
  );
}

describe('AccessRequestsView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useCurrentUser).mockReturnValue(currentUser(['admin']));
    vi.mocked(accessRequestsAPI.list).mockImplementation(async (status) => ({
      requests: status === 'approved' ? [approved] : status === 'pending' ? [pending] : [],
      total: 1,
    }));
  });

  afterEach(() => {
    cleanup();
  });

  it('refuses non-admins without calling the API', () => {
    vi.mocked(useCurrentUser).mockReturnValue(currentUser([]));
    renderView();

    expect(screen.getByText('Platform administrators only')).toBeInTheDocument();
    expect(accessRequestsAPI.list).not.toHaveBeenCalled();
  });

  it('shows a failed list read and lists the requests on retry', async () => {
    vi.mocked(accessRequestsAPI.list).mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    renderView();
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('New Person')).toBeInTheDocument();
  });

  it('shows an unknown request status without decision actions', async () => {
    vi.mocked(accessRequestsAPI.list).mockResolvedValueOnce({
      requests: [{ ...pending, status: 'under_review' as AccessRequest['status'] }],
      total: 1,
    });

    renderView();

    const row = await screen.findByRole('row', { name: /New Person/ });
    expect(within(row).getByText('Unknown status')).toBeInTheDocument();
    expect(within(row).queryByRole('button')).toBeNull();
  });

  it('lists pending requests and approves one, then shows the invite link', async () => {
    vi.mocked(accessRequestsAPI.approve).mockResolvedValue({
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

    await waitFor(() =>
      expect(accessRequestsAPI.approve).toHaveBeenCalledWith(
        pending.id,
        { workspace_name: 'Acme Bio', grant_demo_workspace: true, platform_admin: true },
        expect.stringMatching(/^ui-/)
      )
    );
    expect(await screen.findByLabelText('Invite link')).toHaveValue(
      'https://beta.fermplot.com/invite/accept?token=abc'
    );
    expect(screen.getByText(/forward this link if it doesn't arrive/i)).toBeInTheDocument();
  });

  it('closes the approve dialog on a 409 and refreshes the list', async () => {
    vi.mocked(accessRequestsAPI.approve).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'access_request_not_pending' } })
    );
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    const listed = vi.mocked(accessRequestsAPI.list).mock.calls.length;
    await user.click(screen.getByRole('button', { name: 'Approve' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Approve and create account' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByRole('alert')).toHaveTextContent('That request was already decided.');
    expect(vi.mocked(accessRequestsAPI.list).mock.calls.length).toBeGreaterThan(listed);
  });

  it('declines after confirmation', async () => {
    vi.mocked(accessRequestsAPI.decline).mockResolvedValue({
      request: { ...pending, status: 'declined' },
    });
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    await user.click(screen.getByRole('button', { name: 'Decline' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Decline' }));

    await waitFor(() => expect(accessRequestsAPI.decline).toHaveBeenCalledWith(pending.id));
  });

  it('re-issues an invite from the approved tab', async () => {
    vi.mocked(usersAPI.invite).mockResolvedValue({
      invite_url: 'https://beta.fermplot.com/invite/accept?token=fresh',
      invite_expires_at: '2026-08-30T10:00:00Z',
    });
    const user = userEvent.setup();
    renderView();

    await screen.findByText('New Person');
    await user.click(screen.getByRole('tab', { name: 'Approved' }));
    await screen.findByText('Done Person');
    await user.click(screen.getByRole('button', { name: 'Resend invite' }));

    await waitFor(() => expect(usersAPI.invite).toHaveBeenCalledWith(approved.user_id));
    expect(await screen.findByLabelText('Invite link')).toHaveValue(
      'https://beta.fermplot.com/invite/accept?token=fresh'
    );
  });

  it('points an account that already has a password at a reset', async () => {
    vi.mocked(usersAPI.invite).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'user_has_password' } })
    );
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
