import { existsSync } from 'node:fs';
import path from 'node:path';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuthLayout from '@/app/(auth)/layout';
import DashboardLayout from '@/app/(dashboard)/layout';
import NotFound from '@/app/not-found';

vi.mock('@/components/workspace-app-shell', () => ({
  WorkspaceAppShell: ({ children }: { children: React.ReactNode }) => (
    <div>
      <aside data-testid="sidebar">Sidebar</aside>
      {children}
    </div>
  ),
}));

vi.mock('next/image', () => ({
  default: (props: { alt: string }) => <span role="img" aria-label={props.alt || 'logo'} />,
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
