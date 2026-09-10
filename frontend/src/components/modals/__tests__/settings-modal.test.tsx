import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SettingsModal } from '../settings-modal';

const shortcutMocks = vi.hoisted(() => ({
  isModalOpen: vi.fn((modalId: string) => modalId === 'settings'),
  openModal: vi.fn(),
  closeModal: vi.fn(),
}));
const access = vi.hoisted(() => ({ role: 'scientist', agentAccess: true }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ principal: { active_workspace: { id: 'w', role: access.role } } }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: (capability: string) => capability === 'agent_access' && access.agentAccess,
  }),
}));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({
    shortcuts: [],
    isMac: false,
    toggleModal: vi.fn(),
    ...shortcutMocks,
  }),
}));

vi.mock('next-themes', () => ({
  useTheme: () => ({ theme: 'system', resolvedTheme: 'light', setTheme: vi.fn() }),
}));

describe('SettingsModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'settings');
    access.role = 'scientist';
    access.agentAccess = true;
  });

  it('links to agent credentials only for a scientist or admin with the capability on', () => {
    const { unmount } = render(<SettingsModal />);
    expect(screen.getByRole('link', { name: 'Agent credentials' })).toHaveAttribute(
      'href',
      '/settings/agent-credentials'
    );
    unmount();

    access.role = 'technician';
    const technician = render(<SettingsModal />);
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
    technician.unmount();

    access.role = 'admin';
    access.agentAccess = false;
    render(<SettingsModal />);
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
  });

  it('opens from the shared modal registry rather than a trigger of its own', () => {
    shortcutMocks.isModalOpen.mockReturnValue(false);
    const { unmount } = render(<SettingsModal />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    unmount();

    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'settings');
    render(<SettingsModal />);
    expect(screen.getByRole('dialog', { name: 'Settings' })).toBeInTheDocument();
  });

  it('describes itself, so Radix has an aria-describedby to point at', () => {
    render(<SettingsModal />);

    expect(screen.getByRole('dialog')).toHaveAccessibleDescription('Preferences for this browser.');
  });

  it('offers the theme control and nothing that is only a promise', () => {
    render(<SettingsModal />);

    expect(screen.getByRole('radio', { name: 'System theme' })).toBeInTheDocument();
    expect(screen.queryByText(/Other Settings/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/will be available here in the future/i)).not.toBeInTheDocument();
  });
});
