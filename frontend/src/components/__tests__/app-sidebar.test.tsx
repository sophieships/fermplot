import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { shortcutMocks } from '@/__tests__/keyboard-shortcuts-mock';
import { renderAt } from '@/__tests__/memory-router';
import { SidebarProvider } from '@/components/ui/sidebar';
import { AppSidebar } from '../app-sidebar';

const authMocks = vi.hoisted(() => ({ platformRoles: [] as string[] }));
const capabilityMocks = vi.hoisted(() => ({
  artifacts: false,
  reports: false,
  loading: false,
  error: null as Error | null,
}));
const accessRequestMocks = vi.hoisted(() => ({
  pendingCount: null as number | null,
  usePendingAccessRequestCount: vi.fn(),
}));

vi.mock(
  '@/components/keyboard-shortcuts-provider',
  () => import('@/__tests__/keyboard-shortcuts-mock')
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { platform_roles: authMocks.platformRoles },
  }),
}));

vi.mock('@/hooks/use-pending-access-request-count', () => ({
  usePendingAccessRequestCount: (options: { enabled: boolean }) => {
    accessRequestMocks.usePendingAccessRequestCount(options);
    return accessRequestMocks.pendingCount;
  },
}));

vi.mock('@/components/nav-user', () => ({ NavUser: () => null }));
vi.mock('@/components/modals/settings-modal', () => ({ SettingsModal: () => null }));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: (capability: string) =>
      capability === 'artifacts'
        ? capabilityMocks.artifacts
        : capability === 'reports' && capabilityMocks.reports,
    isLoading: capabilityMocks.loading,
    error: capabilityMocks.error,
  }),
}));

function renderSidebar(url = '/') {
  return renderAt(
    url,
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>
  );
}

describe('AppSidebar information architecture', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authMocks.platformRoles = [];
    accessRequestMocks.pendingCount = null;
    capabilityMocks.artifacts = false;
    capabilityMocks.reports = false;
    capabilityMocks.loading = false;
    capabilityMocks.error = null;
  });

  it('lists the saved-evidence surfaces only while the artifacts capability is on', async () => {
    const { unmount } = await renderSidebar();
    for (const name of ['Artifacts', 'Boards']) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
    }
    unmount();

    capabilityMocks.artifacts = true;
    await renderSidebar();
    expect(screen.getByRole('link', { name: 'Artifacts' })).toHaveAttribute('href', '/artifacts');
    expect(screen.getByRole('link', { name: 'Boards' })).toHaveAttribute('href', '/boards');
  });

  it('groups the analysis and data surfaces under their headings', async () => {
    await renderSidebar();

    for (const label of ['Analyze', 'Data']) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    for (const [name, href] of [
      ['Dashboard', '/'],
      ['Experiments', '/experiments'],
      ['Runs', '/runs'],
      ['Compare', '/analytics/compare'],
      ['Analytics', '/analytics'],
      ['Upload', '/upload'],
      ['Data library', '/data-library'],
      ['Metrics', '/data-library/metrics'],
      ['Source profiles', '/data-library/source-profiles'],
    ] as const) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
    }
  });

  it('shows the Admin group only to platform admins', async () => {
    await renderSidebar();
    expect(screen.queryByText('Admin')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Access requests' })).not.toBeInTheDocument();

    authMocks.platformRoles = ['admin'];
    await renderSidebar();
    expect(screen.getByText('Admin')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Access requests' })).toHaveAttribute(
      'href',
      '/admin/access-requests'
    );
  });

  it('asks for the pending count only on behalf of platform admins', async () => {
    await renderSidebar();
    expect(accessRequestMocks.usePendingAccessRequestCount).toHaveBeenCalledWith({
      enabled: false,
    });

    authMocks.platformRoles = ['admin'];
    await renderSidebar();
    expect(accessRequestMocks.usePendingAccessRequestCount).toHaveBeenLastCalledWith({
      enabled: true,
    });
  });

  it('shows the pending count beside Access requests, and nothing when it is unknown', async () => {
    authMocks.platformRoles = ['admin'];
    accessRequestMocks.pendingCount = 3;
    const { unmount } = await renderSidebar();
    expect(screen.getByRole('status', { name: '3 pending' })).toHaveTextContent('3');
    unmount();

    accessRequestMocks.pendingCount = null;
    await renderSidebar();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('opens the help dialog through the shared modal state', async () => {
    await renderSidebar();

    await userEvent.click(screen.getByRole('button', { name: 'Get help' }));

    expect(shortcutMocks.openModal).toHaveBeenCalledWith('help');
  });

  it('routes no secondary item to a link', async () => {
    await renderSidebar();

    for (const title of ['Settings', 'Get help', 'Search']) {
      expect(screen.queryByRole('link', { name: title })).not.toBeInTheDocument();
    }
  });
});

describe('AppSidebar active item', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authMocks.platformRoles = ['admin'];
    accessRequestMocks.pendingCount = null;
  });

  function activeLinkNames(): string[] {
    return screen
      .getAllByRole('link')
      .filter((link) => link.getAttribute('data-active') === 'true')
      .map((link) => link.textContent ?? '');
  }

  it.each([
    ['/', 'Dashboard'],
    ['/experiments', 'Experiments'],
    ['/experiments/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Experiments'],
    ['/runs', 'Runs'],
    ['/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Runs'],
    ['/analytics', 'Analytics'],
    ['/analytics/compare', 'Compare'],
    ['/data-library', 'Data library'],
    ['/data-library/metrics', 'Metrics'],
    ['/data-library/source-profiles/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Source profiles'],
    ['/upload', 'Upload'],
    ['/admin/access-requests', 'Access requests'],
  ])('marks exactly one item active on %s', async (pathname, expected) => {
    await renderSidebar(pathname);

    expect(activeLinkNames()).toEqual([expected]);
  });

  it('marks nothing active on a route no nav item owns', async () => {
    await renderSidebar('/settings/profile');

    expect(activeLinkNames()).toEqual([]);
  });
});

it('shows Reports only after successful enabled discovery', async () => {
  capabilityMocks.reports = true;
  const view = await renderSidebar();
  expect(screen.getByRole('link', { name: 'Reports' })).toHaveAttribute('href', '/reports');
  capabilityMocks.loading = true;
  view.rerender(
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>
  );
  expect(screen.queryByRole('link', { name: 'Reports' })).toBeNull();
  capabilityMocks.loading = false;
  capabilityMocks.error = new Error('Discovery failed');
  view.rerender(
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>
  );
  expect(screen.queryByRole('link', { name: 'Reports' })).toBeNull();
  capabilityMocks.error = null;
  capabilityMocks.reports = false;
  view.rerender(
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>
  );
  expect(screen.queryByRole('link', { name: 'Reports' })).toBeNull();
});
