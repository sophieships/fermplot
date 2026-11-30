import { cleanup, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError, ValidationError } from '@/lib/api/errors';
import { ForgotPasswordForm, RECEIVED_MESSAGE } from '../components/forgot-password-form';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { forgotPassword: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

async function submit(email = 'ada@example.com') {
  await userEvent.type(screen.getByLabelText('Email'), email);
  await userEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
}

describe('ForgotPasswordForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it('submits the address and shows the one acknowledgement on a 202', async () => {
    vi.mocked(authAPI.forgotPassword).mockResolvedValue({ status: 'received' });
    await renderAt('/', <ForgotPasswordForm />);

    await submit();

    expect(authAPI.forgotPassword).toHaveBeenCalledWith({ email: 'ada@example.com' });
    expect(await screen.findByText(RECEIVED_MESSAGE)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it.each([
    [429, 'Too Many', /too many attempts/i],
    [503, 'Unavailable', /not available right now/i],
  ])('explains a %i and acknowledges nothing', async (status, statusText, message) => {
    vi.mocked(authAPI.forgotPassword).mockRejectedValue(new APIError(status, statusText));
    await renderAt('/', <ForgotPasswordForm />);

    await submit();

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByText(RECEIVED_MESSAGE)).not.toBeInTheDocument();
  });

  it('asks for a valid address when client validation refuses it', async () => {
    vi.mocked(authAPI.forgotPassword).mockImplementation(() => {
      throw new ValidationError('Request validation failed', null);
    });
    await renderAt('/', <ForgotPasswordForm />);

    await submit('not-an-address');

    expect(await screen.findByRole('alert')).toHaveTextContent(/valid email/i);
  });

  it('links back to sign in from the form', async () => {
    await renderAt('/', <ForgotPasswordForm />);

    expect(screen.getByLabelText('Email')).toHaveAttribute('type', 'email');
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });
});
