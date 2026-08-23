import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SidebarProvider } from '@/components/ui/sidebar';
import { AppSidebar } from '../app-sidebar';

const shortcutMocks = vi.hoisted(() => ({ openModal: vi.fn() }));
const authMocks = vi.hoisted(() => ({ platformRoles: [] as string[] }));
const accessRequestMocks = vi.hoisted(() => ({
  pendingCount: null as number | null,
  usePendingAccessRequestCount: vi.fn(),
}));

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

vi.mock('@/components/nav-main', () => ({
  NavMain: ({ items }: { items: { title: string; url: string; badge?: number | null }[] }) => (
    <nav>
      {items.map((item) => (
        <a key={item.url} href={item.url}>
          {item.title}
          {item.badge ? <span data-testid="badge">{item.badge}</span> : null}
        </a>
      ))}
    </nav>
  ),
}));
vi.mock('@/components/nav-data', () => ({ NavData: () => null }));
vi.mock('@/components/nav-user', () => ({ NavUser: () => null }));
vi.mock('@/components/modals/settings-modal', () => ({ SettingsModal: () => null }));

function renderSidebar() {
  return render(
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>
  );
}

describe('AppSidebar secondary navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authMocks.platformRoles = [];
    accessRequestMocks.pendingCount = null;
  });

  it('shows the Access requests link only to platform admins', () => {
    renderSidebar();
    expect(screen.queryByRole('link', { name: 'Access requests' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Runs' })).toBeInTheDocument();
  });

  it('links platform admins to /admin/access-requests', () => {
    authMocks.platformRoles = ['admin'];
    renderSidebar();
    expect(screen.getByRole('link', { name: 'Access requests' })).toHaveAttribute(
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

  it('shows the pending count beside Access requests, and nothing when it is unknown', () => {
    authMocks.platformRoles = ['admin'];
    accessRequestMocks.pendingCount = 3;
    const { unmount } = renderSidebar();
    expect(screen.getByTestId('badge')).toHaveTextContent('3');
    unmount();

    accessRequestMocks.pendingCount = null;
    renderSidebar();
    expect(screen.queryByTestId('badge')).not.toBeInTheDocument();
  });

  it('opens the help dialog through the shared modal state', async () => {
    renderSidebar();

    await userEvent.click(screen.getByRole('button', { name: 'Get Help' }));

    expect(shortcutMocks.openModal).toHaveBeenCalledWith('help');
  });

  it('routes no secondary item to a link', () => {
    renderSidebar();

    // Every secondary item opens a modal; none of them navigate.
    for (const title of ['Settings', 'Get Help', 'Search']) {
      expect(screen.queryByRole('link', { name: title })).not.toBeInTheDocument();
    }
  });
});
