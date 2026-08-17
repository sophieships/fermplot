import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SidebarProvider } from '@/components/ui/sidebar';
import { AppSidebar } from '../app-sidebar';

const shortcutMocks = vi.hoisted(() => ({ openModal: vi.fn() }));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({ openModal: shortcutMocks.openModal }),
}));

vi.mock('@/components/nav-main', () => ({ NavMain: () => null }));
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
  });

  it('opens the help dialog through the shared modal state', async () => {
    renderSidebar();

    await userEvent.click(screen.getByRole('button', { name: 'Get Help' }));

    expect(shortcutMocks.openModal).toHaveBeenCalledWith('help');
  });

  it('routes no secondary item to a link', () => {
    renderSidebar();

    // Settings and Get Help used to carry decorative /settings and /help hrefs that 404.
    for (const title of ['Settings', 'Get Help', 'Search']) {
      expect(screen.queryByRole('link', { name: title })).not.toBeInTheDocument();
    }
  });
});
