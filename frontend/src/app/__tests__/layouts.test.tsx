import { existsSync } from 'node:fs';
import path from 'node:path';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuthLayout from '@/app/(auth)/layout';
import DashboardLayout from '@/app/(dashboard)/layout';
import RootLayout from '@/app/layout';
import NotFound from '@/app/not-found';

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

afterEach(() => {
  cleanup();
});

describe('route group layouts', () => {
  it('renders the dashboard boundary inside auth and outside the private shell', () => {
    render(
      <RootLayout>
        <DashboardLayout>
          <p>Runs content</p>
        </DashboardLayout>
      </RootLayout>
    );

    expect(screen.getByTestId('auth-provider')).toContainElement(
      screen.getByTestId('session-boundary')
    );
    expect(screen.getByTestId('session-boundary')).toContainElement(screen.getByTestId('sidebar'));
    expect(screen.getByText('Runs content')).toBeInTheDocument();
  });

  it('keeps the / dashboard inside the (dashboard) group', () => {
    const appDir = path.resolve(__dirname, '..');
    expect(existsSync(path.join(appDir, '(dashboard)', 'page.tsx'))).toBe(true);
    expect(existsSync(path.join(appDir, 'page.tsx'))).toBe(false);
  });

  it('renders the root not-found inside the shell', () => {
    render(<NotFound />);

    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
    expect(screen.getByText('Page not found')).toBeInTheDocument();
  });

  it('renders auth routes without the sidebar', () => {
    render(
      <AuthLayout>
        <p>Sign-in card</p>
      </AuthLayout>
    );

    expect(screen.queryByTestId('sidebar')).not.toBeInTheDocument();
    expect(screen.queryByTestId('session-boundary')).not.toBeInTheDocument();
    expect(screen.getByText('Sign-in card')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /fermPlot/ })).toHaveAttribute('href', '/login');
  });
});
