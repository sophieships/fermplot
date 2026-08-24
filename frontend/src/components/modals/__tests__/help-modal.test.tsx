import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ONBOARDING_STEPS } from '@/lib/onboarding';
import { HelpModal } from '../help-modal';

const shortcutMocks = vi.hoisted(() => ({
  isModalOpen: vi.fn((modalId: string) => modalId === 'help'),
  openModal: vi.fn(),
  closeModal: vi.fn(),
}));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({
    shortcuts: [],
    isMac: false,
    toggleModal: vi.fn(),
    ...shortcutMocks,
  }),
}));

describe('HelpModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'help');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('stays closed while the help modal is not open', () => {
    shortcutMocks.isModalOpen.mockReturnValue(false);
    render(<HelpModal />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('renders the getting started steps', () => {
    render(<HelpModal />);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    for (const step of ONBOARDING_STEPS) {
      expect(screen.getByText(step)).toBeInTheDocument();
    }
  });

  it('links to the database reference this app serves', () => {
    render(<HelpModal />);

    const databaseLink = screen.getByRole('link', { name: /Database reference/ });
    expect(databaseLink).toHaveAttribute('href', '/api/docs/database');
    expect(databaseLink).toHaveAttribute('target', '_blank');
  });

  it('offers no documentation link until a deployment names one', () => {
    // The repository defaults it used to fall back to are private, so they 404 for
    // everyone outside the project. No link beats a broken one.
    render(<HelpModal />);

    expect(screen.queryByRole('link', { name: /Documentation/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Report an issue/ })).not.toBeInTheDocument();
  });

  it('shows the documentation link a deployment configures', () => {
    vi.stubEnv('NEXT_PUBLIC_DOCS_URL', 'https://docs.example.com');
    render(<HelpModal />);

    expect(screen.getByRole('link', { name: /Documentation/ })).toHaveAttribute(
      'href',
      'https://docs.example.com'
    );
  });

  it('closes itself when the dialog is dismissed', async () => {
    render(<HelpModal />);

    await userEvent.keyboard('{Escape}');

    expect(shortcutMocks.closeModal).toHaveBeenCalledWith('help');
  });

  it('swaps the help dialog for the keyboard shortcuts dialog', async () => {
    render(<HelpModal />);

    await userEvent.click(screen.getByRole('button', { name: 'Show keyboard shortcuts' }));

    // The registry holds one modal at a time, so opening the shortcut list is the
    // whole handoff -- help does not have to close itself first.
    expect(shortcutMocks.openModal).toHaveBeenCalledWith('keyboardShortcuts');
  });
});
