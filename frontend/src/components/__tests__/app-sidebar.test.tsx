import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SidebarProvider } from '@/components/ui/sidebar';
import { AppSidebar } from '../app-sidebar';

const shortcutMocks = vi.hoisted(() => ({ openModal: vi.fn() }));
const authMocks = vi.hoisted(() => ({ platformRoles: [] as string[] }));
const capabilityMocks = vi.hoisted(() => ({ artifacts: false, reports: false, loading: false, error: null as Error | null }));
const routeMock = vi.hoisted(() => ({ pathname: '/' }));
const accessRequestMocks = vi.hoisted(() => ({
  pendingCount: null as number | null,
  usePendingAccessRequestCount: vi.fn(),
}));

vi.mock('next/navigation', () => ({ usePathname: () => routeMock.pathname }));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({ openModal: shortcutMocks.openModal }),
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { platform_roles: authMocks.platformRoles },
  }),
}));

vi.mock('@/features/access-requests/hooks/use-access-requests', () => ({
  usePendingAccessRequestCount: (options: { enabled: boolean }) => {
    accessRequestMocks.usePendingAccessRequestCount(options);
    return accessRequestMocks.pendingCount;
  },
}));

vi.mock('@/components/nav-user', () => ({ NavUser: () => null }));
vi.mock('@/components/modals/settings-modal', () => ({ SettingsModal: () => null }));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: (capability: string) => capability === 'artifacts' ? capabilityMocks.artifacts : capability === 'reports' && capabilityMocks.reports,
    isLoading: capabilityMocks.loading,
    error: capabilityMocks.error,
  }),
}));

function renderSidebar() {
  return render(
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
    routeMock.pathname = '/';
  });

  it('lists the saved-evidence surfaces only while the artifacts capability is on', () => {
    const { unmount } = renderSidebar();
    for (const name of ['Artifacts', 'Boards']) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
    }
    unmount();

    capabilityMocks.artifacts = true;
    renderSidebar();
    expect(screen.getByRole('link', { name: 'Artifacts' })).toHaveAttribute('href', '/artifacts');
    expect(screen.getByRole('link', { name: 'Boards' })).toHaveAttribute('href', '/boards');
  });

  it('groups the analysis and data surfaces under their headings', () => {
    renderSidebar();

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
      ['Data Library', '/data-library'],
      ['Metrics', '/data-library/metrics'],
    ] as const) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
    }
  });

  it('keeps the planned surfaces behind the feature flag', () => {
    renderSidebar();

    for (const name of ['Projects', 'Equipment', 'Team', 'Reports']) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
    }
  });

  it('shows the Admin group only to platform admins', () => {
    renderSidebar();
    expect(screen.queryByText('Admin')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Access Requests' })).not.toBeInTheDocument();

    authMocks.platformRoles = ['admin'];
    renderSidebar();
    expect(screen.getByText('Admin')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Access Requests' })).toHaveAttribute(
      'href',
      '/admin/access-requests'
    );
  });

  it('asks for the pending count only on behalf of platform admins', () => {
    renderSidebar();
    expect(accessRequestMocks.usePendingAccessRequestCount).toHaveBeenCalledWith({
      enabled: false,
    });

    authMocks.platformRoles = ['admin'];
    renderSidebar();
    expect(accessRequestMocks.usePendingAccessRequestCount).toHaveBeenLastCalledWith({
      enabled: true,
    });
  });

  it('shows the pending count beside Access Requests, and nothing when it is unknown', () => {
    authMocks.platformRoles = ['admin'];
    accessRequestMocks.pendingCount = 3;
    const { unmount } = renderSidebar();
    expect(screen.getByRole('status', { name: '3 pending' })).toHaveTextContent('3');
    unmount();

    accessRequestMocks.pendingCount = null;
    renderSidebar();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('opens the help dialog through the shared modal state', async () => {
    renderSidebar();

    await userEvent.click(screen.getByRole('button', { name: 'Get Help' }));

    expect(shortcutMocks.openModal).toHaveBeenCalledWith('help');
  });

  it('routes no secondary item to a link', () => {
    renderSidebar();

    for (const title of ['Settings', 'Get Help', 'Search']) {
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
    ['/data-library', 'Data Library'],
    ['/data-library/metrics', 'Metrics'],
    ['/upload', 'Upload'],
    ['/admin/access-requests', 'Access Requests'],
  ])('marks exactly one item active on %s', (pathname, expected) => {
    routeMock.pathname = pathname;
    renderSidebar();

    expect(activeLinkNames()).toEqual([expected]);
  });

  it('marks nothing active on a route no nav item owns', () => {
    routeMock.pathname = '/settings/profile';
    renderSidebar();

    expect(activeLinkNames()).toEqual([]);
  });
});


it('shows Reports only after successful enabled discovery, independent of planned surfaces', () => {
  capabilityMocks.reports = true;
  const view = renderSidebar();
  expect(screen.getByRole('link', { name: 'Reports' })).toHaveAttribute('href', '/reports');
  capabilityMocks.loading = true;
  view.rerender(<SidebarProvider><AppSidebar /></SidebarProvider>);
  expect(screen.queryByRole('link', { name: 'Reports' })).toBeNull();
  capabilityMocks.loading = false;
  capabilityMocks.error = new Error('Discovery failed');
  view.rerender(<SidebarProvider><AppSidebar /></SidebarProvider>);
  expect(screen.queryByRole('link', { name: 'Reports' })).toBeNull();
  capabilityMocks.error = null;
  capabilityMocks.reports = false;
  view.rerender(<SidebarProvider><AppSidebar /></SidebarProvider>);
  expect(screen.queryByRole('link', { name: 'Reports' })).toBeNull();
});
