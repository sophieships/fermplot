import { createMemoryHistory, RouterProvider } from '@tanstack/react-router';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { setAuthMode } from '@/lib/auth-mode';
import { createAppRouter } from '@/router';

vi.mock('@/lib/api/endpoints/auth', () => ({ authAPI: { me: vi.fn() } }));
vi.mock('@/features/auth/components/login-form', () => ({ LoginForm: () => <p>Sign-in card</p> }));
vi.mock('@/features/auth/components/accept-invite-form', () => ({
  AcceptInviteForm: () => <p>Invite card</p>,
}));

function renderAt(path: string) {
  const router = createAppRouter(createMemoryHistory({ initialEntries: [path] }));
  render(<RouterProvider router={router} />);
  return router;
}

describe('private routes without a session', () => {
  beforeEach(() => {
    vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
  });

  afterEach(() => {
    cleanup();
  });

  it('send the visitor to /login with the page they asked for under jwt mode', async () => {
    setAuthMode('jwt');
    const router = renderAt('/runs/abc?tab=data');

    expect(await screen.findByText('Sign-in card')).toBeInTheDocument();
    expect(router.state.location.href).toBe('/login?next=%2Fruns%2Fabc%3Ftab%3Ddata');
  });

  it('leave a public route alone under jwt mode', async () => {
    setAuthMode('jwt');
    const router = renderAt('/login?next=%2Fruns');

    expect(await screen.findByText('Sign-in card')).toBeInTheDocument();
    await waitFor(() => expect(authAPI.me).toHaveBeenCalled());
    expect(router.state.location.href).toBe('/login?next=%2Fruns');
  });

  it('send a visitor already known to be signed out to /login when they open one', async () => {
    setAuthMode('jwt');
    const router = renderAt('/login');
    expect(await screen.findByText('Sign-in card')).toBeInTheDocument();
    await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(1));

    await act(() => router.navigate({ to: '/runs' }));

    await waitFor(() => expect(router.state.location.href).toBe('/login?next=%2Fruns'));
    expect(authAPI.me).toHaveBeenCalledTimes(1);
  });

  it('stay put outside jwt mode', async () => {
    setAuthMode('disabled');
    const router = renderAt('/runs');

    await waitFor(() => expect(authAPI.me).toHaveBeenCalled());
    expect(await screen.findAllByText('Not signed in')).not.toHaveLength(0);
    expect(router.state.location.pathname).toBe('/runs');
  });
});

describe('token pages', () => {
  beforeEach(() => {
    vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
  });

  afterEach(() => {
    cleanup();
  });

  it('send no referrer when reached inside the app', async () => {
    setAuthMode('jwt');
    const router = renderAt('/login');
    expect(await screen.findByText('Sign-in card')).toBeInTheDocument();

    await act(() => router.navigate({ to: '/invite/accept', search: { token: 'secret' } }));

    expect(await screen.findByText('Invite card')).toBeInTheDocument();
    expect(document.head.querySelector('meta[name="referrer"]')).toHaveAttribute(
      'content',
      'no-referrer'
    );
  });
});
