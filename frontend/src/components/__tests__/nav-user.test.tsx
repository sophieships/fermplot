import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NavUser } from '@/components/nav-user';
import { SidebarProvider } from '@/components/ui/sidebar';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

const toastMocks = vi.hoisted(() => ({ error: vi.fn() }));

vi.mock('sonner', () => ({ toast: { error: toastMocks.error } }));

const workspace = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'development-sandbox',
  name: 'Development Sandbox',
  role: 'scientist',
};
const companyWorkspace = {
  id: '00000000-0000-0000-0000-000000000101',
  slug: 'fictional-company-history',
  name: 'Fictional Company History',
  role: 'admin',
};

function principal(email: string | null): Principal {
  return {
    id: '00000000-0000-0000-0000-000000000200',
    display_name: 'Developer',
    principal_type: 'user',
    roles: [],
    email,
    platform_roles: [],
    workspaces: [workspace],
    active_workspace: workspace,
    catalogue_stale: false,
    demo: false,
    example_workspace_id: null,
    context_required: false,
  };
}

function workspaceAdminPrincipal(): Principal {
  return {
    ...principal('workspace-administrator@fermplot.local'),
    display_name: 'Workspace Administrator',
    roles: ['admin'],
    platform_roles: ['admin'],
    workspaces: [{ ...workspace, role: 'admin' }, companyWorkspace],
    active_workspace: { ...workspace, role: 'admin' },
  };
}

function currentUser(overrides: Partial<ReturnType<typeof useCurrentUser>> = {}) {
  return {
    principal: principal('developer@fermplot.local'),
    isLoading: false,
    isSwitching: false,
    isAuthenticated: true,
    isWorkspaceReady: true,
    activeDevPersona: null,
    devPersonaSelectionEnabled: false,
    scopeKey: 'developer:sandbox',
    hasRole: () => false,
    selectDevPersona: vi.fn(),
    selectWorkspace: vi.fn(),
    signIn: vi.fn(),
    signOut: vi.fn().mockResolvedValue(undefined),
    retry: vi.fn(),
    error: null,
    ...overrides,
  } satisfies ReturnType<typeof useCurrentUser>;
}

function renderNav(): void {
  render(
    <SidebarProvider>
      <NavUser />
    </SidebarProvider>
  );
}

describe('NavUser', () => {
  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'jwt');
    toastMocks.error.mockClear();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    cleanup();
  });

  it('renders the server principal and removes unsupported account actions', async () => {
    vi.mocked(useCurrentUser).mockReturnValue(currentUser());
    const user = userEvent.setup();
    renderNav();

    expect(screen.getByText('Developer')).toBeInTheDocument();
    expect(screen.getByText('developer@fermplot.local')).toBeInTheDocument();
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();

    await user.click(
      screen.getByRole('button', {
        name: 'D Developer developer@fermplot.local Development Sandbox',
      })
    );

    expect(screen.queryByText('Account')).not.toBeInTheDocument();
    expect(screen.queryByText('Billing')).not.toBeInTheDocument();
    expect(screen.queryByText('Log out')).not.toBeInTheDocument();
  });

  it('omits the email row when the principal has no email', () => {
    vi.mocked(useCurrentUser).mockReturnValue(currentUser({ principal: principal(null) }));
    renderNav();

    expect(screen.getByText('Developer')).toBeInTheDocument();
    expect(screen.queryByText('developer@fermplot.local')).not.toBeInTheDocument();
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
  });

  it('shows an honest retry state when identity loading fails', async () => {
    const retry = vi.fn();
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({
        principal: null,
        isAuthenticated: false,
        isWorkspaceReady: false,
        retry,
        error: new Error('offline'),
      })
    );
    const user = userEvent.setup();
    renderNav();

    await user.click(screen.getByRole('button', { name: 'Retry identity' }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it('exposes a semantic workspace switcher only for multi-membership users', async () => {
    const selectWorkspace = vi.fn().mockResolvedValue(undefined);
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({
        principal: workspaceAdminPrincipal(),
        selectWorkspace,
      })
    );
    const user = userEvent.setup();
    renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'WA Workspace Administrator workspace-administrator@fermplot.local Development Sandbox',
      })
    );

    expect(screen.getByText('Switch workspace')).toBeInTheDocument();
    const companyOption = screen.getByRole('menuitemradio', {
      name: 'Fictional Company History admin',
    });
    await user.click(companyOption);
    expect(selectWorkspace).toHaveBeenCalledWith(companyWorkspace.id);
  });

  it('tells the user when the workspace switch fails', async () => {
    const selectWorkspace = vi.fn().mockRejectedValue(new Error('switch refused'));
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({
        principal: workspaceAdminPrincipal(),
        selectWorkspace,
      })
    );
    const user = userEvent.setup();
    renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'WA Workspace Administrator workspace-administrator@fermplot.local Development Sandbox',
      })
    );
    await user.click(
      screen.getByRole('menuitemradio', { name: 'Fictional Company History admin' })
    );

    await waitFor(() =>
      expect(toastMocks.error).toHaveBeenCalledWith('Could not switch workspace. Try again.')
    );
  });

  it('supports keyboard navigation and selection in the workspace switcher', async () => {
    const selectWorkspace = vi.fn().mockResolvedValue(undefined);
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({
        principal: workspaceAdminPrincipal(),
        selectWorkspace,
      })
    );
    const user = userEvent.setup();
    renderNav();
    const profileButton = screen.getByRole('button', {
      name: 'WA Workspace Administrator workspace-administrator@fermplot.local Development Sandbox',
    });
    profileButton.focus();

    await user.keyboard('{Enter}');
    expect(screen.getByRole('menuitemradio', { name: 'Development Sandbox admin' })).toHaveFocus();

    await user.keyboard('{ArrowDown}{Enter}');
    expect(selectWorkspace).toHaveBeenCalledWith(companyWorkspace.id);
  });

  it('exposes the persona selector only when development gating is active', async () => {
    const selectDevPersona = vi.fn().mockResolvedValue(undefined);
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({
        activeDevPersona: 'developer',
        devPersonaSelectionEnabled: true,
        selectDevPersona,
      })
    );
    const user = userEvent.setup();
    renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'D Developer developer@fermplot.local Development Sandbox',
      })
    );

    expect(screen.getByText('Development profile')).toBeInTheDocument();
    await user.click(screen.getByRole('menuitemradio', { name: 'Company Scientist' }));
    expect(selectDevPersona).toHaveBeenCalledWith('company-scientist');
  });
  it('offers Sign out at the bottom of the menu under jwt mode', async () => {
    const signOut = vi.fn().mockResolvedValue(undefined);
    vi.mocked(useCurrentUser).mockReturnValue(currentUser({ signOut }));
    const user = userEvent.setup();
    renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'D Developer developer@fermplot.local Development Sandbox',
      })
    );
    const items = screen.getAllByRole('menuitem');
    expect(items.at(-1)).toHaveTextContent('Sign out');

    await user.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    expect(signOut).toHaveBeenCalledTimes(1);
  });

  it('hides Sign out and keeps the persona group intact in disabled mode', async () => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'disabled');
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({ activeDevPersona: 'developer', devPersonaSelectionEnabled: true })
    );
    const user = userEvent.setup();
    renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'D Developer developer@fermplot.local Development Sandbox',
      })
    );

    expect(screen.getByText('Development profile')).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Sign out' })).not.toBeInTheDocument();
  });

  it('links the signed-out row to /login under jwt mode, and stays inert otherwise', () => {
    vi.mocked(useCurrentUser).mockReturnValue(
      currentUser({ principal: null, isAuthenticated: false, isWorkspaceReady: false })
    );
    renderNav();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    cleanup();

    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'disabled');
    renderNav();
    expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Not signed in' })).toBeDisabled();
  });
});
