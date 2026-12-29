import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { type TestUser } from '@/__tests__/test-auth';
import { WorkspaceAppShell } from '../workspace-app-shell';

vi.mock('@/components/stale-catalogue-banner', () => ({
  StaleCatalogueBanner: () => null,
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

let signedInAs: TestUser;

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
    signedInAs = { scopeKey: 'principal:workspace-a', principal: {} };
  });

  afterEach(() => vi.restoreAllMocks());

  it.each([
    [null, 'Demo workspace: read-only, simulated data.'],
    [
      {
        id: 'public',
        name: 'Public example',
        role: 'viewer',
        slug: 'public-example',
        dataset_citation: {
          authors: ['A. Author'],
          doi: '10.5281/zenodo.5846028',
          license: 'CC-BY-4.0',
          publisher: 'Zenodo',
          title: 'Example dataset',
          year: 2022,
        },
      },
      'Public example is read-only.',
    ],
  ])(
    'marks a demo session as read-only and links to the access request form (%j)',
    async (workspace, banner) => {
      signedInAs = {
        scopeKey: 'principal:workspace-a',
        principal: { demo: true, active_workspace: workspace },
      };
      const { router } = await renderAt('/runs', <WorkspaceAppShell>Runs</WorkspaceAppShell>, {
        auth: () => signedInAs,
      });
      expect(screen.getByRole('status', { name: banner })).toBeInTheDocument();
      fireEvent.click(screen.getByRole('link', { name: 'Request access' }));
      await waitFor(() => expect(router.state.location.href).toBe('/request-access'));
    }
  );

  it('shows no demo banner to an ordinary session', async () => {
    signedInAs = {
      scopeKey: 'principal:workspace-a',
      principal: { demo: false },
    };
    await renderAt('/runs', <WorkspaceAppShell>Runs</WorkspaceAppShell>, {
      auth: () => signedInAs,
    });
    expect(screen.queryByText(/Demo workspace/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Request access' })).not.toBeInTheDocument();
  });

  it('remounts route state when the workspace scope changes', async () => {
    const rendered = await renderAt(
      '/runs',
      <WorkspaceAppShell>
        <StatefulWorkspace />
      </WorkspaceAppShell>,
      { auth: () => signedInAs }
    );

    fireEvent.click(screen.getByRole('button', { name: 'Selected 0' }));
    expect(screen.getByRole('button', { name: 'Selected 1' })).toBeInTheDocument();

    signedInAs = { scopeKey: 'principal:workspace-b', principal: {} };
    rendered.rerender(
      <WorkspaceAppShell>
        <StatefulWorkspace />
      </WorkspaceAppShell>
    );

    expect(screen.getByRole('button', { name: 'Selected 0' })).toBeInTheDocument();
  });

  it('offers a direct retry when identity loading fails', async () => {
    const retry = vi.fn();
    signedInAs = {
      scopeKey: 'anonymous',
      principal: null,
      isAuthenticated: false,
      isWorkspaceReady: false,
      error: new Error('backend unavailable'),
      retry,
    };

    await renderAt(
      '/runs',
      <WorkspaceAppShell>
        <p>Hidden content</p>
      </WorkspaceAppShell>,
      { auth: () => signedInAs }
    );

    expect(screen.getByText('Identity unavailable')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
