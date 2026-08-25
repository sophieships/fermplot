import { existsSync } from 'node:fs';
import path from 'node:path';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuthLayout from '@/app/(auth)/layout';
import DashboardLayout from '@/app/(dashboard)/layout';
import RootLayout from '@/app/layout';
import NotFound from '@/app/not-found';

// next/font/google runs the Google Fonts loader at module load, which needs the network
// and a Next build context. The real loader's only contract this file cares about is the
// `.variable` class name, so stand in for it with the class each font would emit.
vi.mock('next/font/google', () => ({
  Geist: () => ({ variable: '--font-geist-sans' }),
  Geist_Mono: () => ({ variable: '--font-geist-mono' }),
  JetBrains_Mono: () => ({ variable: '--font-jetbrains-mono' }),
}));

vi.mock('@/components/query-provider', () => ({
  QueryProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

vi.mock('@/providers/auth-provider', () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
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
  it('renders dashboard routes inside the workspace shell', () => {
    render(
      <DashboardLayout>
        <p>Runs content</p>
      </DashboardLayout>
    );

    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
    expect(screen.getByText('Runs content')).toBeInTheDocument();
  });

  it('keeps the / dashboard inside the (dashboard) group', () => {
    // The dashboard page must sit under (dashboard)/ to get the shell and the
    // auth gate; at the app root it would render bare and query anonymously.
    const appDir = path.resolve(__dirname, '..');
    expect(existsSync(path.join(appDir, '(dashboard)', 'page.tsx'))).toBe(true);
    expect(existsSync(path.join(appDir, 'page.tsx'))).toBe(false);
  });

  it('renders the root not-found inside the shell', () => {
    render(<NotFound />);

    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
    expect(screen.getByText('Page Not Found')).toBeInTheDocument();
  });

  it('declares every font variable on <html> so Tailwind preflight can read them', () => {
    // Tailwind v4 sets `font-family` on `html` from `--font-sans`. On `<body>` (where
    // these classes used to live) the variable is out of scope and Geist never renders.
    render(
      <RootLayout>
        <p>Page</p>
      </RootLayout>
    );

    // React hoists <html>/<body> out of the render container onto the real document,
    // so the class list to assert on is the document element's.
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
    expect(screen.getByText('Sign-in card')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /fermPlot/ })).toHaveAttribute('href', '/login');
  });
});
