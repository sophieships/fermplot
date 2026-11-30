import { existsSync } from 'node:fs';
import path from 'node:path';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuthLayout from '@/app/(auth)/layout';
import DashboardLayout from '@/app/(dashboard)/layout';
import RootLayout from '@/app/layout';
import NotFound from '@/app/not-found';

// next/font/local is a compile-time transform that vitest does not run; only the
// `.variable` class name matters here.
vi.mock('geist/font/sans', () => ({ GeistSans: { variable: '--font-geist-sans' } }));
vi.mock('geist/font/mono', () => ({ GeistMono: { variable: '--font-geist-mono' } }));
vi.mock('next/font/local', () => ({
  default: ({ variable }: { variable: string }) => ({ variable }),
}));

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

  it('declares every font variable on <html> so Tailwind preflight can read them', () => {
    render(
      <RootLayout>
        <p>Page</p>
      </RootLayout>
    );

    // React hoists <html>/<body> onto the real document, so assert on the document element.
    const htmlClass = document.documentElement.className;
    expect(htmlClass).toContain('--font-geist-sans');
    expect(htmlClass).toContain('--font-geist-mono');
    expect(htmlClass).toContain('--font-jetbrains-mono');
    expect(document.body.className).not.toContain('--font-geist-sans');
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
