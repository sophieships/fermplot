import { cleanup, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { renderAt } from '@/__tests__/memory-router';
import { type TestUser } from '@/__tests__/test-auth';
import { toast } from '@/__tests__/toast-mock';
import { NavUser } from '@/components/nav-user';
import { SidebarProvider } from '@/components/ui/sidebar';
import type { Principal } from '@/lib/api/endpoints/auth';
import { setAuthMode } from '@/lib/auth-mode';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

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
  return principalFixture({
    display_name: 'Developer',
    email,
    workspaces: [workspace],
    active_workspace: workspace,
  });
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

const developer = { principal: principal('developer@fermplot.local') } satisfies TestUser;
let signedInAs: TestUser;

async function renderNav(): Promise<void> {
  await renderAt(
    '/',
    <SidebarProvider>
      <NavUser />
    </SidebarProvider>,
    { auth: signedInAs }
  );
}

describe('NavUser', () => {
  beforeEach(() => {
    setAuthMode('jwt');
  });

  afterEach(() => {
    cleanup();
  });

  it('renders the server principal and removes unsupported account actions', async () => {
    signedInAs = developer;
    const user = userEvent.setup();
    await renderNav();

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

  it('omits the email row when the principal has no email', async () => {
    signedInAs = { ...developer, principal: principal(null) };
    await renderNav();

    expect(screen.getByText('Developer')).toBeInTheDocument();
    expect(screen.queryByText('developer@fermplot.local')).not.toBeInTheDocument();
    expect(screen.getByText('Development Sandbox')).toBeInTheDocument();
  });

  it('shows an honest retry state when identity loading fails', async () => {
    const retry = vi.fn();
    signedInAs = {
      ...developer,
      principal: null,
      isAuthenticated: false,
      isWorkspaceReady: false,
      retry,
      error: new Error('offline'),
    };
    const user = userEvent.setup();
    await renderNav();

    await user.click(screen.getByRole('button', { name: 'Retry identity' }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it('exposes a semantic workspace switcher only for multi-membership users', async () => {
    const selectWorkspace = vi.fn().mockResolvedValue(undefined);
    signedInAs = { ...developer, principal: workspaceAdminPrincipal(), selectWorkspace };
    const user = userEvent.setup();
    await renderNav();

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
    signedInAs = { ...developer, principal: workspaceAdminPrincipal(), selectWorkspace };
    const user = userEvent.setup();
    await renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'WA Workspace Administrator workspace-administrator@fermplot.local Development Sandbox',
      })
    );
    await user.click(
      screen.getByRole('menuitemradio', { name: 'Fictional Company History admin' })
    );

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Could not switch workspace. Try again.')
    );
  });

  it('supports keyboard navigation and selection in the workspace switcher', async () => {
    const selectWorkspace = vi.fn().mockResolvedValue(undefined);
    signedInAs = { ...developer, principal: workspaceAdminPrincipal(), selectWorkspace };
    const user = userEvent.setup();
    await renderNav();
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
    signedInAs = {
      ...developer,
      activeDevPersona: 'developer',
      devPersonaSelectionEnabled: true,
      selectDevPersona,
    };
    const user = userEvent.setup();
    await renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'D Developer developer@fermplot.local Development Sandbox',
      })
    );

    expect(screen.getByText('Development profile')).toBeInTheDocument();
    await user.click(screen.getByRole('menuitemradio', { name: 'Company Scientist' }));
    expect(selectDevPersona).toHaveBeenCalledWith('company-scientist');
  });
  it('starts linking only when the owner chooses the account action', async () => {
    setAuthMode('jwt', 'enabled');
    signedInAs = developer;
    const user = userEvent.setup();
    await renderNav();
    const submit = vi
      .spyOn(HTMLFormElement.prototype, 'requestSubmit')
      .mockImplementation(() => {});
    try {
      await user.click(screen.getByRole('button', { name: /developer@fermplot.local/ }));
      expect(submit).not.toHaveBeenCalled();
      await user.click(screen.getByRole('menuitem', { name: 'Link institution account' }));
      expect(submit.mock.contexts[0]).toHaveAttribute('method', 'post');
      expect(submit.mock.contexts[0]).toHaveAttribute('action', '/api/auth/oidc/start?link=true');
    } finally {
      submit.mockRestore();
    }
  });

  it('offers Sign out at the bottom of the menu under jwt mode', async () => {
    const signOut = vi.fn().mockResolvedValue(undefined);
    signedInAs = { ...developer, signOut };
    const user = userEvent.setup();
    await renderNav();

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
    setAuthMode('disabled');
    signedInAs = { ...developer, activeDevPersona: 'developer', devPersonaSelectionEnabled: true };
    const user = userEvent.setup();
    await renderNav();

    await user.click(
      screen.getByRole('button', {
        name: 'D Developer developer@fermplot.local Development Sandbox',
      })
    );

    expect(screen.getByText('Development profile')).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Sign out' })).not.toBeInTheDocument();
  });

  it('links the signed-out row to /login under jwt mode, and stays inert otherwise', async () => {
    signedInAs = { ...developer, principal: null, isAuthenticated: false, isWorkspaceReady: false };
    await renderNav();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    cleanup();

    setAuthMode('disabled');
    await renderNav();
    expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Not signed in' })).toBeDisabled();
  });
});
