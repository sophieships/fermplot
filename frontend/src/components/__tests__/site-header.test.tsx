import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SiteHeader } from '../site-header';

const mocks = vi.hoisted(() => ({ openModal: vi.fn() }));

const routeMock = vi.hoisted(() => ({ pathname: '/runs' }));

vi.mock('next/navigation', () => ({ usePathname: () => routeMock.pathname }));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({ openModal: mocks.openModal, isMac: true }),
}));

vi.mock('@/components/theme-toggle', () => ({ ThemeToggleButton: () => null }));

vi.mock('@/components/ui/sidebar', () => ({ SidebarTrigger: () => <button type="button" /> }));

describe('SiteHeader', () => {
  beforeEach(() => {
    routeMock.pathname = '/runs';
  });

  it('renders the pathname as a spaced, navigation-cased breadcrumb', () => {
    routeMock.pathname = '/data-library/metrics';
    render(<SiteHeader />);

    const trail = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(trail).toHaveTextContent('Data Library / Metrics');
    expect(within(trail).getByRole('link', { name: 'Data Library' })).toHaveAttribute(
      'href',
      '/data-library'
    );
  });

  it('opens the command palette from the search trigger', () => {
    render(<SiteHeader />);

    const trigger = screen.getByRole('button', { name: /Search/ });
    expect(trigger).toHaveTextContent('⌘ + K');

    fireEvent.click(trigger);
    expect(mocks.openModal).toHaveBeenCalledWith('search');
  });
});
