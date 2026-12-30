import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { openModalId, renderInChrome } from '@/__tests__/app-chrome';
import { HelpModal } from '../help-modal';

describe('HelpModal', () => {
  it('swaps the help dialog for the keyboard shortcuts dialog', async () => {
    await renderInChrome(<HelpModal />, { open: 'help' });

    await userEvent.click(screen.getByRole('button', { name: 'Show keyboard shortcuts' }));

    expect(openModalId()).toBe('keyboardShortcuts');
  });
});
