import { cleanup, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { renderAppAt } from './memory-router';

vi.mock('@/components/query-provider', async () => {
  const { testQueryWrapper } = await import('./query-client');
  return { QueryProvider: testQueryWrapper() };
});

vi.mock('@/providers/auth-provider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/providers/auth-provider')>()),
  AuthProvider: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock('@/components/session-boundary', () => ({
  SessionBoundary: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock('@/components/capability-gate', () => ({
  CapabilityGate: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock('@/components/workspace-app-shell', async () => {
  const { Link } = await import('@tanstack/react-router');
  return {
    WorkspaceAppShell: ({ children }: { children: React.ReactNode }) => (
      <div>
        <nav>
          <Link to="/">Home</Link>
        </nav>
        {children}
      </div>
    ),
  };
});

vi.mock('@/features/dashboard/dashboard-view', () => ({ default: () => <p>Dashboard content</p> }));
vi.mock('@/features/runs/runs-view', () => ({
  default: () => {
    throw new Error('Runs table crashed');
  },
}));

vi.mock(
  '@/lib/api/endpoints/reports',
  () =>
    ({ reportsAPI: { list: vi.fn(), get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/reports')
    >
);

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  vi.spyOn(console, 'warn').mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('shows a failed query as a load error with retry, inside a usable shell', async () => {
  vi.mocked(reportsAPI.list)
    .mockRejectedValueOnce(new Error('Reports are offline'))
    .mockResolvedValueOnce({ schema_version: 1, items: [], next_cursor: null });
  const user = userEvent.setup();
  renderAppAt('/reports');

  expect(await screen.findByRole('alert')).toHaveTextContent('Reports are offline');
  expect(screen.getByRole('link', { name: 'Home' })).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Retry' }));
  expect(
    await screen.findByText('No report has been published in this workspace yet.')
  ).toBeInTheDocument();
});

it('keeps the shell usable when a view throws while rendering', async () => {
  const user = userEvent.setup();
  renderAppAt('/runs');

  expect(await screen.findByText('This page is temporarily unavailable')).toBeInTheDocument();
  expect(screen.getByText('Runs table crashed')).toBeInTheDocument();

  await user.click(screen.getByRole('link', { name: 'Home' }));
  expect(await screen.findByText('Dashboard content')).toBeInTheDocument();
  expect(screen.queryByText('This page is temporarily unavailable')).not.toBeInTheDocument();
});
