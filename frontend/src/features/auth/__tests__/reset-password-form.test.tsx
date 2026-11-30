import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { mockCurrentUser, signIn, submitPasswords } from '@/__tests__/auth-form';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { navigation } from '@/__tests__/navigation-mock';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { INVALID_RESET_MESSAGE, ResetPasswordForm } from '../components/reset-password-form';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { passwordResetPreview: vi.fn(), resetPassword: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

const principal = principalFixture();
const preview = { email: 'ada@example.com', display_name: 'Ada' };

const STRONG = 'a-perfectly-long-password';
const setPasswords = (password: string) =>
  submitPasswords('Set new password and sign in', password);

describe('ResetPasswordForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigation.search = 'token=abc.def';
    mockCurrentUser();
    vi.mocked(authAPI.passwordResetPreview).mockResolvedValue(preview);
  });

  afterEach(() => {
    cleanup();
  });

  it('previews the link, sets the password, seeds the provider and goes to /runs', async () => {
    vi.mocked(authAPI.resetPassword).mockResolvedValue(principal);
    render(<ResetPasswordForm />);

    expect(await screen.findByText('Choose a new password, Ada')).toBeInTheDocument();
    expect(authAPI.passwordResetPreview).toHaveBeenCalledWith('abc.def');
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');

    await setPasswords(STRONG);

    expect(authAPI.resetPassword).toHaveBeenCalledWith({ token: 'abc.def', password: STRONG });
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(navigation.replace).toHaveBeenCalledWith('/runs');
  });

  it('shows the invalid state for a 400 preview with a way to ask for a new link', async () => {
    vi.mocked(authAPI.passwordResetPreview).mockRejectedValue(new APIError(400, 'Bad Request'));
    render(<ResetPasswordForm />);

    expect(await screen.findByText(INVALID_RESET_MESSAGE)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Request a new link' })).toHaveAttribute(
      'href',
      '/forgot-password'
    );
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it('checks the link again from the unavailable state and then shows the form', async () => {
    vi.mocked(authAPI.passwordResetPreview)
      .mockRejectedValueOnce(new APIError(503, 'Service Unavailable'))
      .mockResolvedValue(preview);
    render(<ResetPasswordForm />);

    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Choose a new password, Ada')).toBeInTheDocument();
    expect(authAPI.passwordResetPreview).toHaveBeenCalledTimes(2);
  });

  it('offers sign-in from the unavailable state', async () => {
    vi.mocked(authAPI.passwordResetPreview).mockRejectedValue(new TypeError('Failed to fetch'));
    render(<ResetPasswordForm />);

    expect(await screen.findByRole('link', { name: 'Back to sign in' })).toHaveAttribute(
      'href',
      '/login'
    );
  });
});
