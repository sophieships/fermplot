import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useCurrentUser } from '@/providers/auth-provider';
import { WorkspaceAppShell } from '../workspace-app-shell';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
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

vi.mock('@/components/modals/keyboard-shortcuts-modal', () => ({
  KeyboardShortcutsModal: () => null,
}));

vi.mock('@/components/modals/search-modal', () => ({
  SearchModal: () => null,
}));

vi.mock('@/components/site-header', () => ({
  SiteHeader: () => <header>Header</header>,
}));

vi.mock('@/components/ui/sidebar', () => ({
  SidebarInset: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
  SidebarProvider: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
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
  };
}

function BrokenWorkspace({ shouldThrow }: { shouldThrow: boolean }): React.ReactElement {
  if (shouldThrow) throw new Error('workspace A failed');
  return <p>Workspace B content</p>;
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
});
