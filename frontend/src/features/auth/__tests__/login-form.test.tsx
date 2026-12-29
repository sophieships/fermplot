import { cleanup, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { signIn } from '@/__tests__/auth-form';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { renderAt } from '@/__tests__/memory-router';
import { type TestUser } from '@/__tests__/test-auth';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError, ValidationError } from '@/lib/api/errors';
import { LoginForm } from '../components/login-form';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { login: vi.fn(), demoAvailability: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

const principal = principalFixture();

async function fillAndSubmit(email = 'ada@example.com', password = 'correct horse') {
  await userEvent.type(screen.getByLabelText('Email'), email);
  await userEvent.type(screen.getByLabelText('Password'), password);
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
}

let signedInAs: TestUser;

describe('LoginForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(authAPI.demoAvailability).mockResolvedValue({ available: false });
    signedInAs = { signIn, isAuthenticated: false };
  });

  afterEach(() => {
    cleanup();
  });

  it('submits the credentials, seeds the provider and goes to /runs in place of sign-in', async () => {
    vi.mocked(authAPI.login).mockResolvedValue(principal);
    const { router } = await renderAt('/login', <LoginForm />, { auth: signedInAs });

    await fillAndSubmit();

    expect(authAPI.login).toHaveBeenCalledWith({
      email: 'ada@example.com',
      password: 'correct horse',
    });
    expect(signIn).toHaveBeenCalledWith(principal);
    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(1);
  });

  it('offers the demo only when the server says it is available', async () => {
    vi.mocked(authAPI.demoAvailability).mockResolvedValue({ available: true });
    await renderAt('/login', <LoginForm />, { auth: signedInAs });

    expect(await screen.findByRole('link', { name: 'Try the demo' })).toHaveAttribute(
      'href',
      '/demo'
    );
  });

  it.each([
    ['unavailable', () => Promise.resolve({ available: false })],
    ['unreachable', () => Promise.reject(new APIError(503, 'Service Unavailable'))],
  ])('hides the demo when the server reports it %s', async (_case, answer) => {
    vi.mocked(authAPI.demoAvailability).mockImplementation(answer);
    await renderAt('/login', <LoginForm />, { auth: signedInAs });

    await waitFor(() => expect(authAPI.demoAvailability).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole('link', { name: 'Try the demo' })).not.toBeInTheDocument();
  });

  it('shows one generic message on 401 and keeps the field values', async () => {
    vi.mocked(authAPI.login).mockRejectedValue(new APIError(401, 'Unauthorized'));
    const { router } = await renderAt('/login', <LoginForm />, { auth: signedInAs });

    await fillAndSubmit('ada@example.com', 'wrong');

    expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is incorrect.');
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');
    expect(screen.getByLabelText('Password')).toHaveValue('wrong');
    expect(signIn).not.toHaveBeenCalled();
    expect(router.state.location.href).toBe('/login');
  });

  it('shows a distinct message on 429', async () => {
    vi.mocked(authAPI.login).mockRejectedValue(new APIError(429, 'Too Many Requests'));
    await renderAt('/login', <LoginForm />, { auth: signedInAs });

    await fillAndSubmit();

    expect(await screen.findByRole('alert')).toHaveTextContent(/too many sign-in attempts/i);
  });

  it('reports an invalid email without calling the server', async () => {
    vi.mocked(authAPI.login).mockImplementation(() => {
      throw new ValidationError('Request validation failed', null);
    });
    await renderAt('/login', <LoginForm />, { auth: signedInAs });

    await fillAndSubmit('not-an-email', 'whatever');

    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a valid email address.');
  });

  it.each([
    ['same-origin', 'next=%2Fruns%2Fabc%3Ftab%3Ddata', '/runs/abc?tab=data'],
    ['external', 'next=https%3A%2F%2Fevil.example', '/runs'],
  ])('resolves the %s ?next= after sign-in', async (_case, search, destination) => {
    vi.mocked(authAPI.login).mockResolvedValue(principal);
    const { router } = await renderAt(`/login?${search}`, <LoginForm />, { auth: signedInAs });

    await fillAndSubmit();

    await waitFor(() => expect(router.state.location.href).toBe(destination));
  });

  it('sends an already-signed-in visitor on to next', async () => {
    signedInAs = { signIn, isAuthenticated: true };
    const { router } = await renderAt('/login?next=%2Fanalytics', <LoginForm />, {
      auth: signedInAs,
    });

    await waitFor(() => expect(router.state.location.href).toBe('/analytics'));
    expect(authAPI.login).not.toHaveBeenCalled();
  });

  it('binds labels to inputs and links to the access request form', async () => {
    await renderAt('/login', <LoginForm />, { auth: signedInAs });

    expect(screen.getByLabelText('Email')).toHaveAttribute('type', 'email');
    expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'password');
    expect(screen.getByRole('link', { name: 'Request access' })).toHaveAttribute(
      'href',
      '/request-access'
    );
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute(
      'href',
      '/forgot-password'
    );
  });
});
