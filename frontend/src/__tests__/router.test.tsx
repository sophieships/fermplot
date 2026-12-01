import { createMemoryHistory, RouterProvider } from '@tanstack/react-router';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createAppRouter, parseSearch } from '@/router';

vi.mock('@/components/query-provider', () => ({
  QueryProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

vi.mock('@/providers/auth-provider', () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="auth-provider">{children}</div>
  ),
}));

vi.mock('@/components/session-boundary', () => ({
  SessionBoundary: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="session-boundary">{children}</div>
  ),
}));

vi.mock('@/components/workspace-app-shell', () => ({
  WorkspaceAppShell: ({ children }: { children: React.ReactNode }) => (
    <div>
      <aside data-testid="sidebar">Sidebar</aside>
      {children}
    </div>
  ),
}));

vi.mock('@/features/runs/runs-view', () => ({ default: () => <p>Runs content</p> }));
vi.mock('@/features/dashboard/dashboard-view', () => ({ default: () => <p>Dashboard content</p> }));
vi.mock('@/features/auth/components/login-form', () => ({ LoginForm: () => <p>Sign-in card</p> }));
vi.mock('@/features/upload-batch/batch-view', () => ({
  default: ({ revisionId, batchId }: { revisionId: string; batchId: string | null }) => (
    <p>{`Batch ${revisionId} ${batchId}`}</p>
  ),
}));

function renderAt(path: string) {
  const router = createAppRouter(createMemoryHistory({ initialEntries: [path] }));
  render(<RouterProvider router={router} />);
  return router;
}

afterEach(() => {
  cleanup();
});

describe('app routes', () => {
  it('renders a workspace page inside the session boundary, inside auth', async () => {
    renderAt('/runs');

    expect(await screen.findByText('Runs content')).toBeInTheDocument();
    expect(screen.getByTestId('auth-provider')).toContainElement(
      screen.getByTestId('session-boundary')
    );
    expect(screen.getByTestId('session-boundary')).toContainElement(screen.getByTestId('sidebar'));
  });

  it('renders the / dashboard inside the workspace shell', async () => {
    renderAt('/');

    expect(await screen.findByText('Dashboard content')).toBeInTheDocument();
    expect(screen.getByTestId('session-boundary')).toContainElement(screen.getByTestId('sidebar'));
  });

  it('renders an unknown path as not found inside the shell', async () => {
    renderAt('/no-such-page');

    expect(await screen.findByText('Page not found')).toBeInTheDocument();
    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
    expect(screen.getByTestId('auth-provider')).toContainElement(screen.getByTestId('sidebar'));
  });

  it('renders auth routes without the sidebar and titles the document', async () => {
    renderAt('/login');

    expect(await screen.findByText('Sign-in card')).toBeInTheDocument();
    expect(screen.queryByTestId('sidebar')).not.toBeInTheDocument();
    expect(screen.queryByTestId('session-boundary')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /fermPlot/ })).toHaveAttribute('href', '/login');
    await waitFor(() => expect(document.title).toBe('Sign in · fermPlot'));
  });

  it('titles a page without its own title fermPlot', async () => {
    document.title = 'stale';
    renderAt('/runs');

    await waitFor(() => expect(document.title).toBe('fermPlot'));
  });

  it('opens a batch only for exactly one revision', async () => {
    renderAt('/data-library/source-profiles/p1/batch?revision=r1&batch=b1');
    expect(await screen.findByText('Batch r1 b1')).toBeInTheDocument();
    cleanup();

    renderAt('/data-library/source-profiles/p1/batch?batch=b1');
    expect(await screen.findByText('Page not found')).toBeInTheDocument();
    cleanup();

    renderAt('/data-library/source-profiles/p1/batch?revision=r1&revision=r2');
    expect(await screen.findByText('Page not found')).toBeInTheDocument();
  });

  it('sends /dashboard to / with its query', async () => {
    const router = renderAt('/dashboard?sample=one&sample=two');

    expect(await screen.findByText('Dashboard content')).toBeInTheDocument();
    expect(router.state.location.href).toBe('/?sample=one&sample=two');
  });
});

describe('search strings', () => {
  it('reads a key named like an Object property as its own value', () => {
    expect(parseSearch('?constructor=literal&toString=one&toString=two')).toEqual({
      constructor: 'literal',
      toString: ['one', 'two'],
    });
  });

  it('keeps search values as the raw strings in the URL', async () => {
    const router = renderAt('/?q=123&q=0042&flag=');
    await screen.findByText('Dashboard content');

    expect(router.state.location.search).toEqual({ q: ['123', '0042'], flag: '' });
    expect(router.state.location.href).toBe('/?q=123&q=0042&flag=');

    await act(() => router.navigate({ href: '/?q=true' }));
    expect(router.state.location.search).toEqual({ q: 'true' });
    expect(router.state.location.href).toBe('/?q=true');
  });
});
