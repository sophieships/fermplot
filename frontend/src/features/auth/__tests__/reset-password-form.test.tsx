import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { INVALID_RESET_MESSAGE, ResetPasswordForm } from '../components/reset-password-form';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: { passwordResetPreview: vi.fn(), resetPassword: vi.fn() },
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
  display_name: 'Ada',
  principal_type: 'user',
  roles: ['admin'],
  email: 'ada@example.com',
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

async function setPasswords(password: string) {
  await userEvent.type(screen.getByLabelText('Password'), password);
  await userEvent.type(screen.getByLabelText('Confirm password'), password);
  await userEvent.click(screen.getByRole('button', { name: 'Set new password and sign in' }));
}

describe('ResetPasswordForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigation.search = 'token=abc.def';
    vi.mocked(useCurrentUser).mockReturnValue({ signIn } as unknown as ReturnType<
      typeof useCurrentUser
    >);
    vi.mocked(authAPI.passwordResetPreview).mockResolvedValue({
      email: 'ada@example.com',
      display_name: 'Ada',
    });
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
});
