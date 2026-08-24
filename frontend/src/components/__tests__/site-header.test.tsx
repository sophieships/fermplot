import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { pageTitleFromPathname, SiteHeader } from '../site-header';

const mocks = vi.hoisted(() => ({ openModal: vi.fn() }));

vi.mock('next/navigation', () => ({ usePathname: () => '/runs' }));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({ openModal: mocks.openModal, isMac: true }),
}));

vi.mock('@/components/theme-toggle', () => ({ ThemeToggleButton: () => null }));

vi.mock('@/components/ui/sidebar', () => ({ SidebarTrigger: () => <button type="button" /> }));

describe('pageTitleFromPathname', () => {
  it.each([
    ['/', 'Dashboard'],
    ['/runs', 'Runs'],
    ['/analytics/compare', 'Analytics / Compare'],
    ['/data-library/metrics', 'Data Library / Metrics'],
    ['/admin/service-principals', 'Admin / Service Principals'],
    ['/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Runs'],
  ])('renders %s as %s', (pathname, expected) => {
    expect(pageTitleFromPathname(pathname)).toBe(expected);
  });
});

describe('SiteHeader', () => {
  it('titles the page from the route', () => {
    render(<SiteHeader />);

    expect(screen.getByText('Runs')).toBeInTheDocument();
  });

  it('opens the command palette from the search trigger', () => {
    render(<SiteHeader />);

    const trigger = screen.getByRole('button', { name: /Search/ });
    expect(trigger).toHaveTextContent('⌘ + K');

    fireEvent.click(trigger);
    expect(mocks.openModal).toHaveBeenCalledWith('search');
  });
});
