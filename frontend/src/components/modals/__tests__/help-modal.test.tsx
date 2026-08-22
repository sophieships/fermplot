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

const DEFAULT_DOCS_URL =
  'https://github.com/sophieships/fermplot-redesign/blob/main/docs/README.md';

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

  it('links to the documentation, the database reference and the issue tracker', () => {
    render(<HelpModal />);

    expect(screen.getByRole('link', { name: /Documentation/ })).toHaveAttribute(
      'href',
      DEFAULT_DOCS_URL
    );
    const databaseLink = screen.getByRole('link', { name: /Database reference/ });
    expect(databaseLink).toHaveAttribute('href', '/api/docs/database');
    expect(databaseLink).toHaveAttribute('target', '_blank');
    expect(screen.getByRole('link', { name: /Report an issue/ })).toHaveAttribute(
      'href',
      'https://github.com/sophieships/fermplot-redesign/issues'
    );
  });

  it('prefers NEXT_PUBLIC_DOCS_URL over the repository default', () => {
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

    expect(shortcutMocks.closeModal).toHaveBeenCalledWith('help');
    expect(shortcutMocks.openModal).toHaveBeenCalledWith('keyboardShortcuts');
  });
});
