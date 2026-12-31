import { act, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthMode } from '@/lib/auth-mode';
import { stubAppApi } from './app-api';
import { deferredReply, refusal } from './fetch-stub';

async function boot() {
  await act(async () => {
    await import('@/main');
  });
}

describe('app boot', () => {
  let root: HTMLElement;

  beforeEach(() => {
    vi.resetModules();
    root = document.createElement('div');
    root.id = 'root';
    document.body.replaceChildren(root);
    window.history.replaceState(null, '', '/runs');
    return () => window.history.replaceState(null, '', '/');
  });

  it('loads the auth mode once before the first render', async () => {
    const api = stubAppApi({ user: null });
    const answer = deferredReply<{ mode: AuthMode }>();
    api.on('get', '/api/auth/mode', answer.promise);

    await boot();
    expect(root).toBeEmptyDOMElement();
    expect(api.requestsTo('get', '/api/auth/me')).toHaveLength(0);

    await act(async () => answer.resolve({ mode: 'jwt' }));
    // Only the jwt mode sends a signed-out visitor from a workspace page to sign-in.
    expect(await screen.findByLabelText('Password')).toBeInTheDocument();
    expect(window.location.pathname).toBe('/login');
    expect(api.requestsTo('get', '/api/auth/mode')).toHaveLength(1);
  });

  it('shows an error instead of the app when the auth mode does not load', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const api = stubAppApi({ user: null });
    api.on('get', '/api/auth/mode', refusal(503, 'Service unavailable'));

    await boot();

    expect(await screen.findByText('fermPlot is temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(api.requestsTo('get', '/api/auth/me')).toHaveLength(0);
  });
});
