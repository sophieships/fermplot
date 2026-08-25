import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PageContainer } from '@/components/page-container';
import { useCurrentUser } from '@/providers/auth-provider';
import { WorkspaceAppShell } from '../workspace-app-shell';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/runs',
}));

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

// className is forwarded because the shell's layout contract lives in the classes it
// hands these two: see "gives a filling page a bounded box to scroll inside".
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
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(useCurrentUser).mockReturnValue(currentUser('principal:workspace-a') as never);
  });

  afterEach(() => vi.restoreAllMocks());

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

    // `fill` is the page saying it will own the space it is given; `h-svh` is the shell
    // agreeing to bound it. A chain of `min-h-0 flex-1` boxes resolves to nothing until
    // one of them has a definite height, and only this one can.
    expect(screen.getByTestId('sidebar-wrapper')).toHaveClass('has-data-[fill=true]:h-svh');
    expect(screen.getByText('Runs')).toHaveAttribute('data-fill', 'true');

    // The other axis: <main> is a flex item, so without this its automatic minimum is the
    // widest thing inside it and a wide table pushes the page sideways instead of
    // scrolling in place. (happy-dom does no layout, so the widths themselves are the
    // browser pass on the PR, not this test.)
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
