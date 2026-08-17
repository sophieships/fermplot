import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { SiteHeader } from '../site-header';

const mocks = vi.hoisted(() => ({ openModal: vi.fn() }));

vi.mock('next/navigation', () => ({ usePathname: () => '/runs' }));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({ openModal: mocks.openModal, isMac: true }),
}));

vi.mock('@/components/theme-toggle', () => ({ ThemeToggleButton: () => null }));

vi.mock('@/components/ui/sidebar', () => ({ SidebarTrigger: () => <button type="button" /> }));

describe('SiteHeader', () => {
  it('opens the command palette from the search trigger', () => {
    render(<SiteHeader />);

    const trigger = screen.getByRole('button', { name: /Search/ });
    expect(trigger).toHaveTextContent('⌘ + K');

    fireEvent.click(trigger);
    expect(mocks.openModal).toHaveBeenCalledWith('search');
  });
});
