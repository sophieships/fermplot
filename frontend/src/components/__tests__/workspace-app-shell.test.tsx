import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PageContainer } from '@/components/page-container';
import { useCurrentUser } from '@/providers/auth-provider';
import { WorkspaceAppShell } from '../workspace-app-shell';
import { navigation } from '@/__tests__/navigation-mock';

vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

vi.mock('@/components/app-sidebar', () => ({
  AppSidebar: () => <aside>Sidebar</aside>,
}));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  KeyboardShortcutsProvider: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock('@/components/modals/help-modal', () => ({
  HelpModal: () => null,
}));

vi.mock('@/components/modals/keyboard-shortcuts-modal', () => ({
  KeyboardShortcutsModal: () => null,
}));

vi.mock('@/components/modals/search-modal', () => ({
  SearchModal: () => null,
}));

vi.mock('@/components/modals/settings-modal', () => ({
  SettingsModal: () => null,
}));

vi.mock('@/components/site-header', () => ({
  SiteHeader: () => <header>Header</header>,
}));

// className is forwarded: the shell's layout contract lives in the classes it hands these two.
vi.mock('@/components/ui/sidebar', () => ({
  SidebarInset: ({ children, className }: React.ComponentProps<'main'>) => (
    <main className={className}>{children}</main>
  ),
  SidebarProvider: ({ children, className }: React.ComponentProps<'div'>) => (
    <div data-testid="sidebar-wrapper" className={className}>
      {children}
    </div>
  ),
}));

function currentUser(scopeKey: string) {
  return {
    principal: {},
    isLoading: false,
    isSwitching: false,
    isAuthenticated: true,
    isWorkspaceReady: true,
    scopeKey,
    error: null,
    retry: vi.fn(),
  };
}

function BrokenWorkspace({ shouldThrow }: { shouldThrow: boolean }): React.ReactElement {
  if (shouldThrow) throw new Error('workspace A failed');
  return <p>Workspace B content</p>;
}

function StatefulWorkspace(): React.ReactElement {
  const [selectionCount, setSelectionCount] = useState(0);
  return (
    <button type="button" onClick={() => setSelectionCount((count) => count + 1)}>
      Selected {selectionCount}
    </button>
  );
}

describe('WorkspaceAppShell', () => {
  beforeEach(() => {
    navigation.pathname = '/runs';
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(useCurrentUser).mockReturnValue(currentUser('principal:workspace-a') as never);
  });

  afterEach(() => vi.restoreAllMocks());

  it('reports a stale catalogue with the repair link', () => {
    vi.mocked(useCurrentUser).mockReturnValue({
      ...currentUser('principal:workspace-a'), principal: { catalogue_stale: true },
    } as never);
    render(<WorkspaceAppShell>Runs</WorkspaceAppShell>);
    expect(screen.getByRole('status', {
      name: 'Observations withheld: metric catalogue changed',
    })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Review and repair/ })).toHaveAttribute(
      'href',
      'https://github.com/sophieships/fermplot-redesign/blob/main/docs/ops/scientific-readiness.md#reviewed-apply-and-optional-repair'
    );
  });

  it('marks a demo session as read-only and links to the access request form', () => {
    vi.mocked(useCurrentUser).mockReturnValue({
      ...currentUser('principal:workspace-a'),
      principal: { demo: true },
    } as never);
    render(<WorkspaceAppShell>Runs</WorkspaceAppShell>);
    expect(
      screen.getByRole('status', { name: 'Demo workspace: read-only, simulated data.' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Request access' })).toHaveAttribute(
      'href',
      '/request-access'
    );
  });

  it('shows no demo banner to an ordinary session', () => {
    vi.mocked(useCurrentUser).mockReturnValue({
      ...currentUser('principal:workspace-a'),
      principal: { demo: false },
    } as never);
    render(<WorkspaceAppShell>Runs</WorkspaceAppShell>);
    expect(screen.queryByText(/Demo workspace/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Request access' })).not.toBeInTheDocument();
  });

  it('hides the repair link when current or switching workspaces', () => {
    const user = { ...currentUser('principal:workspace-a'), principal: { catalogue_stale: true } };
    vi.mocked(useCurrentUser).mockReturnValue(user as never);
    const rendered = render(<WorkspaceAppShell>Runs</WorkspaceAppShell>);
    expect(screen.getByRole('link', { name: /Review and repair/ })).toBeInTheDocument();
    vi.mocked(useCurrentUser).mockReturnValue({
      ...user, principal: { catalogue_stale: false },
    } as never);
    rendered.rerender(<WorkspaceAppShell>Runs</WorkspaceAppShell>);
    expect(screen.queryByRole('link', { name: /Review and repair/ })).not.toBeInTheDocument();
    vi.mocked(useCurrentUser).mockReturnValue({ ...user, isSwitching: true } as never);
    rendered.rerender(<WorkspaceAppShell>Runs</WorkspaceAppShell>);
    expect(screen.queryByRole('link', { name: /Review and repair/ })).not.toBeInTheDocument();
  });

  it('resets the application error boundary when scope changes', () => {
    const rendered = render(
      <WorkspaceAppShell>
        <BrokenWorkspace shouldThrow />
      </WorkspaceAppShell>
    );

    expect(screen.getByText('Application is temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByText('workspace A failed')).toBeInTheDocument();

    vi.mocked(useCurrentUser).mockReturnValue(currentUser('principal:workspace-b') as never);
    rendered.rerender(
      <WorkspaceAppShell>
        <BrokenWorkspace shouldThrow={false} />
      </WorkspaceAppShell>
    );

    expect(screen.getByText('Workspace B content')).toBeInTheDocument();
    expect(screen.queryByText('Application is temporarily unavailable')).not.toBeInTheDocument();
  });

  it('remounts route state when the workspace scope changes', () => {
    const rendered = render(
      <WorkspaceAppShell>
        <StatefulWorkspace />
      </WorkspaceAppShell>
    );

    fireEvent.click(screen.getByRole('button', { name: 'Selected 0' }));
    expect(screen.getByRole('button', { name: 'Selected 1' })).toBeInTheDocument();

    vi.mocked(useCurrentUser).mockReturnValue(currentUser('principal:workspace-b') as never);
    rendered.rerender(
      <WorkspaceAppShell>
        <StatefulWorkspace />
      </WorkspaceAppShell>
    );

    expect(screen.getByRole('button', { name: 'Selected 0' })).toBeInTheDocument();
  });

  it('gives a filling page a bounded box to scroll inside', () => {
    render(
      <WorkspaceAppShell>
        <PageContainer fill>Runs</PageContainer>
      </WorkspaceAppShell>
    );

    expect(screen.getByTestId('sidebar-wrapper')).toHaveClass('has-data-[fill=true]:h-svh');
    expect(screen.getByText('Runs')).toHaveAttribute('data-fill', 'true');

    expect(screen.getByRole('main')).toHaveClass('min-w-0');
  });

  it('offers a direct retry when identity loading fails', () => {
    const retry = vi.fn();
    vi.mocked(useCurrentUser).mockReturnValue({
      ...currentUser('anonymous'),
      principal: null,
      isAuthenticated: false,
      isWorkspaceReady: false,
      error: new Error('backend unavailable'),
      retry,
    } as never);

    render(
      <WorkspaceAppShell>
        <p>Hidden content</p>
      </WorkspaceAppShell>
    );

    expect(screen.getByText('Identity unavailable')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
