import { cleanup, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { signIn, submitPasswords } from '@/__tests__/auth-form';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { renderAt } from '@/__tests__/memory-router';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { AcceptInviteForm } from '../components/accept-invite-form';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { invitePreview: vi.fn(), acceptInvite: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

const principal = principalFixture({
  display_name: 'New Person',
  roles: ['admin'],
  email: 'new@example.com',
});

const STRONG = 'a-perfectly-long-password';
const INVITE_URL = '/invite/accept?token=abc.def';
const setPasswords = (password: string, confirm = password) =>
  submitPasswords('Set password and sign in', password, confirm);

describe('AcceptInviteForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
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
    const { router } = await renderAt(INVITE_URL, <AcceptInviteForm />, { auth: { signIn } });

    expect(await screen.findByText('Welcome, New Person')).toBeInTheDocument();
    expect(authAPI.invitePreview).toHaveBeenCalledWith('abc.def');
    expect(screen.getByLabelText('Email')).toHaveValue('new@example.com');

    await setPasswords(STRONG);

    expect(authAPI.acceptInvite).toHaveBeenCalledWith({ token: 'abc.def', password: STRONG });
    expect(signIn).toHaveBeenCalledWith(principal);
    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(1);
  });

  it('shows both recovery paths for a 400 preview', async () => {
    vi.mocked(authAPI.invitePreview).mockRejectedValue(new APIError(400, 'Bad Request'));
    await renderAt(INVITE_URL, <AcceptInviteForm />, { auth: { signIn } });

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
    await renderAt('/invite/accept', <AcceptInviteForm />, { auth: { signIn } });

    expect(await screen.findByText(/removed during the beta/)).toBeInTheDocument();
    expect(authAPI.invitePreview).not.toHaveBeenCalled();
  });

  it('refuses a short or mismatched password before submitting', async () => {
    await renderAt(INVITE_URL, <AcceptInviteForm />, { auth: { signIn } });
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
    await renderAt(INVITE_URL, <AcceptInviteForm />, { auth: { signIn } });
    await screen.findByText('Welcome, New Person');

    await setPasswords(STRONG);

    expect(await screen.findByRole('alert')).toHaveTextContent('Password is too common.');
    expect(signIn).not.toHaveBeenCalled();
  });

  it('switches to the invalid state when acceptance answers 400', async () => {
    vi.mocked(authAPI.acceptInvite).mockRejectedValue(new APIError(400, 'Bad Request'));
    await renderAt(INVITE_URL, <AcceptInviteForm />, { auth: { signIn } });
    await screen.findByText('Welcome, New Person');

    await setPasswords(STRONG);

    await waitFor(() => expect(screen.getByText(/removed during the beta/)).toBeInTheDocument());
    expect(signIn).not.toHaveBeenCalled();
  });
});
