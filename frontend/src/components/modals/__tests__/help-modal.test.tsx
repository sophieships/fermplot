import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { openModalId, renderInChrome } from '@/__tests__/app-chrome';
import { ONBOARDING_STEPS } from '@/lib/onboarding';
import { HelpModal } from '../help-modal';

describe('HelpModal', () => {
  it('stays closed while the help modal is not open', async () => {
    await renderInChrome(<HelpModal />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('renders the getting started steps', async () => {
    await renderInChrome(<HelpModal />, { open: 'help' });

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    for (const step of ONBOARDING_STEPS) {
      expect(screen.getByText(step)).toBeInTheDocument();
    }
  });

  it('closes itself when the dialog is dismissed', async () => {
    await renderInChrome(<HelpModal />, { open: 'help' });

    await userEvent.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(openModalId()).toBe('none');
  });

  it('swaps the help dialog for the keyboard shortcuts dialog', async () => {
    await renderInChrome(<HelpModal />, { open: 'help' });

    await userEvent.click(screen.getByRole('button', { name: 'Show keyboard shortcuts' }));

    expect(openModalId()).toBe('keyboardShortcuts');
  });
});
