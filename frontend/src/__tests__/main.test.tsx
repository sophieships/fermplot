import { act, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';

vi.mock('@/lib/api/endpoints/auth', () => ({ authAPI: { mode: vi.fn() } }));

vi.mock('@/router', async () => {
  const { createMemoryHistory, createRootRoute, createRouter } = await import(
    '@tanstack/react-router'
  );
  const { authMode } = await import('@/lib/auth-mode');
  return {
    createAppRouter: () =>
      createRouter({
        routeTree: createRootRoute({ component: () => <p>{`Signed in by ${authMode()}`}</p> }),
        history: createMemoryHistory(),
      }),
  };
});

async function boot() {
  await act(async () => {
    await import('@/main');
  });
}

describe('app boot', () => {
  beforeEach(() => {
    const root = document.createElement('div');
    root.id = 'root';
    document.body.replaceChildren(root);
  });

  afterEach(() => {
    vi.resetModules();
  });

  it('loads the auth mode once before the first render', async () => {
    vi.mocked(authAPI.mode).mockResolvedValue({ mode: 'jwt' });

    await boot();

    expect(await screen.findByText('Signed in by jwt')).toBeInTheDocument();
    expect(authAPI.mode).toHaveBeenCalledTimes(1);
  });

  it('shows an error instead of the app when the auth mode does not load', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(authAPI.mode).mockRejectedValue(new Error('Service unavailable'));

    await boot();

    expect(await screen.findByText('fermPlot is temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByText('Service unavailable')).toBeInTheDocument();
    expect(screen.queryByText(/Signed in by/)).not.toBeInTheDocument();
  });
});
