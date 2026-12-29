import { act, cleanup, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { setAuthMode } from '@/lib/auth-mode';
import { stubAppApi } from './app-api';
import type { ApiFetchStub } from './fetch-stub';
import { renderAppAt } from './memory-router';

let api: ApiFetchStub;

const identityRequests = () => api.requestsTo('get', '/api/auth/me');
const signInCard = () => screen.findByLabelText('Password');

beforeEach(() => {
  api = stubAppApi({ user: null });
});

afterEach(() => {
  cleanup();
});

describe('private routes without a session', () => {
  it('send the visitor to /login with the page they asked for under jwt mode', async () => {
    setAuthMode('jwt');
    const router = renderAppAt('/runs/abc?tab=data');

    expect(await signInCard()).toBeInTheDocument();
    expect(router.state.location.href).toBe('/login?next=%2Fruns%2Fabc%3Ftab%3Ddata');
  });

  it('leave a public route alone under jwt mode', async () => {
    setAuthMode('jwt');
    const router = renderAppAt('/login?next=%2Fruns');

    expect(await signInCard()).toBeInTheDocument();
    await waitFor(() => expect(identityRequests()).toHaveLength(1));
    expect(router.state.location.href).toBe('/login?next=%2Fruns');
  });

  it('send a visitor already known to be signed out to /login when they open one', async () => {
    setAuthMode('jwt');
    const router = renderAppAt('/login');
    expect(await signInCard()).toBeInTheDocument();
    await waitFor(() => expect(identityRequests()).toHaveLength(1));

    await act(() => router.navigate({ to: '/runs' }));

    await waitFor(() => expect(router.state.location.href).toBe('/login?next=%2Fruns'));
    expect(identityRequests()).toHaveLength(1);
  });

  it('stay put outside jwt mode', async () => {
    setAuthMode('disabled');
    const router = renderAppAt('/runs');

    await waitFor(() => expect(identityRequests()).toHaveLength(1));
    expect(await screen.findAllByText('Not signed in')).not.toHaveLength(0);
    expect(router.state.location.pathname).toBe('/runs');
  });
});

describe('token pages', () => {
  it('send no referrer when reached inside the app', async () => {
    setAuthMode('jwt');
    api.on('get', '/api/auth/invite', {
      email: 'ada@example.com',
      display_name: 'Ada',
    });
    const router = renderAppAt('/login');
    expect(await signInCard()).toBeInTheDocument();

    await act(() => router.navigate({ to: '/invite/accept', search: { token: 'secret' } }));

    expect(await screen.findByText('Welcome, Ada')).toBeInTheDocument();
    expect(api.lastRequest('get', '/api/auth/invite').query.get('token')).toBe('secret');
    expect(document.head.querySelector('meta[name="referrer"]')).toHaveAttribute(
      'content',
      'no-referrer'
    );
  });
});
