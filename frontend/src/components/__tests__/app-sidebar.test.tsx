import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SidebarProvider } from '@/components/ui/sidebar';
import { AppSidebar } from '../app-sidebar';

const shortcutMocks = vi.hoisted(() => ({ openModal: vi.fn() }));
const authMocks = vi.hoisted(() => ({ platformRoles: [] as string[] }));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({ openModal: shortcutMocks.openModal }),
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { platform_roles: authMocks.platformRoles },
  }),
}));

vi.mock('@/components/nav-main', () => ({
  NavMain: ({ items }: { items: { title: string; url: string }[] }) => (
    <nav>
      {items.map((item) => (
        <a key={item.url} href={item.url}>
          {item.title}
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
