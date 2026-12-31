import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { currentCatalogue } from '@/__tests__/app-api';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import { setAuthMode } from '@/lib/auth-mode';
import { ThemeProvider } from '../theme-provider';
import { WorkspaceAppShell } from '../workspace-app-shell';

let signedInAs: TestUser;

function renderShell(children: React.ReactNode) {
  return renderApp(
    <ThemeProvider>
      <WorkspaceAppShell>{children}</WorkspaceAppShell>
    </ThemeProvider>,
    { url: '/runs', auth: () => signedInAs }
  );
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
    signedInAs = { scopeKey: 'principal:workspace-a', principal: {} };
    const api = stubApiFetch();
    api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
    api.on('get', '/api/catalogue-status', currentCatalogue);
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
      const { router } = await renderShell('Run list');
      expect(screen.getByRole('status', { name: banner })).toBeInTheDocument();
      fireEvent.click(screen.getByRole('link', { name: 'Request access' }));
      await waitFor(() => expect(router.state.location.href).toBe('/request-access'));
    }
  );

  it('gives a newly signed-in person a next step before their first invitation', async () => {
    setAuthMode('jwt', 'enabled');
    signedInAs = { isWorkspaceReady: false, principal: { active_workspace: null, workspaces: [] } };
    await renderShell('Run list');
    expect(screen.getByText(/ask your administrator/i)).toBeVisible();
    expect(screen.queryByText('Run list')).not.toBeInTheDocument();
  });

  it('shows no demo banner to an ordinary session', async () => {
    signedInAs = {
      scopeKey: 'principal:workspace-a',
      principal: { demo: false },
    };
    await renderShell('Run list');
    expect(screen.getByText('Run list')).toBeInTheDocument();
    expect(screen.queryByText(/Demo workspace/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Request access' })).not.toBeInTheDocument();
  });

  it('remounts route state when the workspace scope changes', async () => {
    const rendered = await renderShell(<StatefulWorkspace />);

    fireEvent.click(screen.getByRole('button', { name: 'Selected 0' }));
    expect(screen.getByRole('button', { name: 'Selected 1' })).toBeInTheDocument();

    signedInAs = { scopeKey: 'principal:workspace-b', principal: {} };
    rendered.rerender(
      <ThemeProvider>
        <WorkspaceAppShell>
          <StatefulWorkspace />
        </WorkspaceAppShell>
      </ThemeProvider>
    );

    expect(screen.getByRole('button', { name: 'Selected 0' })).toBeInTheDocument();
  });

  it('draws the sidebar and header around the page', async () => {
    await renderShell('Run list');

    expect(screen.getByRole('link', { name: 'Experiments' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'breadcrumb' })).toHaveTextContent('Runs');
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

    await renderShell(<p>Hidden content</p>);

    const page = within(screen.getByRole('main'));
    expect(page.getByText('Identity unavailable')).toBeInTheDocument();
    expect(screen.queryByText('Hidden content')).not.toBeInTheDocument();
    fireEvent.click(page.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
