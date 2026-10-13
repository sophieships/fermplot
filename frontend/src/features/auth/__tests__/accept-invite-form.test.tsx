import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { AcceptInviteForm } from '../components/accept-invite-form';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: { invitePreview: vi.fn(), acceptInvite: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

const navigation = vi.hoisted(() => ({
  search: 'token=abc.def',
  replace: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

const principal: Principal = {
  id: '00000000-0000-0000-0000-000000000200',
  display_name: 'New Person',
  principal_type: 'user',
  roles: ['admin'],
  email: 'new@example.com',
  platform_roles: [],
  workspaces: [],
  active_workspace: null,
  catalogue_stale: false,
  demo: false,
  example_workspace_id: null,
  context_required: false,
};

const signIn = vi.fn();
const STRONG = 'a-perfectly-long-password';

async function setPasswords(password: string, confirm = password) {
  await userEvent.type(screen.getByLabelText('Password'), password);
  await userEvent.type(screen.getByLabelText('Confirm password'), confirm);
  await userEvent.click(screen.getByRole('button', { name: 'Set password and sign in' }));
}

describe('AcceptInviteForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigation.search = 'token=abc.def';
    vi.mocked(useCurrentUser).mockReturnValue({ signIn } as unknown as ReturnType<
      typeof useCurrentUser
    >);
    vi.mocked(authAPI.invitePreview).mockResolvedValue({
      email: 'new@example.com',
      display_name: 'New Person',
    });
  });

  afterEach(() => {
    cleanup();
  });

  it('previews the invite, sets the password, seeds the provider and goes to /runs', async () => {
    vi.mocked(authAPI.acceptInvite).mockResolvedValue(principal);
    render(<AcceptInviteForm />);

    expect(await screen.findByText('Welcome, New Person')).toBeInTheDocument();
    expect(authAPI.invitePreview).toHaveBeenCalledWith('abc.def');
    expect(screen.getByLabelText('Email')).toHaveValue('new@example.com');

    await setPasswords(STRONG);

    expect(authAPI.acceptInvite).toHaveBeenCalledWith({ token: 'abc.def', password: STRONG });
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(navigation.replace).toHaveBeenCalledWith('/runs');
  });

  it('shows both recovery paths for a 400 preview', async () => {
    vi.mocked(authAPI.invitePreview).mockRejectedValue(new APIError(400, 'Bad Request'));
    render(<AcceptInviteForm />);

    expect(await screen.findByText(/removed during the beta/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Email me a new sign-in link' })).toHaveAttribute(
      'href',
      '/forgot-password'
    );
    expect(screen.getByRole('link', { name: 'Request access again' })).toHaveAttribute(
      'href',
      '/request-access'
    );
  });

  it('treats a missing token as invalid without calling the server', async () => {
    navigation.search = '';
    render(<AcceptInviteForm />);

    expect(await screen.findByText(/removed during the beta/)).toBeInTheDocument();
    expect(authAPI.invitePreview).not.toHaveBeenCalled();
  });

  it('refuses a short or mismatched password before submitting', async () => {
    render(<AcceptInviteForm />);
    await screen.findByText('Welcome, New Person');

    await setPasswords('short');
    expect(await screen.findByRole('alert')).toHaveTextContent(/at least 12 characters/i);

    await userEvent.clear(screen.getByLabelText('Password'));
    await userEvent.clear(screen.getByLabelText('Confirm password'));
    await setPasswords(STRONG, `${STRONG}-typo`);
    expect(await screen.findByRole('alert')).toHaveTextContent(/do not match/i);

    expect(authAPI.acceptInvite).not.toHaveBeenCalled();
  });

  it('shows the backend policy message on a 422', async () => {
    vi.mocked(authAPI.acceptInvite).mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: { code: 'password_policy', message: 'Password is too common.' },
      })
    );
    render(<AcceptInviteForm />);
    await screen.findByText('Welcome, New Person');

    await setPasswords(STRONG);

    expect(await screen.findByRole('alert')).toHaveTextContent('Password is too common.');
    expect(signIn).not.toHaveBeenCalled();
  });

  it('switches to the invalid state when acceptance answers 400', async () => {
    vi.mocked(authAPI.acceptInvite).mockRejectedValue(new APIError(400, 'Bad Request'));
    render(<AcceptInviteForm />);
    await screen.findByText('Welcome, New Person');

    await setPasswords(STRONG);

    await waitFor(() => expect(screen.getByText(/removed during the beta/)).toBeInTheDocument());
    expect(signIn).not.toHaveBeenCalled();
  });
});
