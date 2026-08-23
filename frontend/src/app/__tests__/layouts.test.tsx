import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuthLayout from '@/app/(auth)/layout';
import DashboardLayout from '@/app/(dashboard)/layout';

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
