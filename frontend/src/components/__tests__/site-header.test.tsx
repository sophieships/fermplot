import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { pageTitleFromPathname, SiteHeader } from '../site-header';

const mocks = vi.hoisted(() => ({ openModal: vi.fn() }));
const routeMock = vi.hoisted(() => ({ pathname: '/runs' }));
const breadcrumbMock = vi.hoisted(() => ({ override: null as string | null }));

vi.mock('next/navigation', () => ({ usePathname: () => routeMock.pathname }));

vi.mock('@/components/breadcrumb-title-provider', () => ({
  useBreadcrumbTitleOverride: () => breadcrumbMock.override,
}));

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

  it('names the record when its page has resolved one', () => {
    expect(
      pageTitleFromPathname('/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Fed-batch 12')
    ).toBe('Runs / Fed-batch 12');
  });

  it('ignores a resolved label on a route with no id to replace', () => {
    expect(pageTitleFromPathname('/runs', 'Fed-batch 12')).toBe('Runs');
  });
});

describe('SiteHeader', () => {
  beforeEach(() => {
    routeMock.pathname = '/runs';
    breadcrumbMock.override = null;
  });

  it('titles the page from the route', () => {
    render(<SiteHeader />);

    expect(screen.getByText('Runs')).toBeInTheDocument();
  });

  it('shows the run name once the run page publishes it', () => {
    routeMock.pathname = '/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
    breadcrumbMock.override = 'Fed-batch 12';
    render(<SiteHeader />);

    expect(screen.getByText('Runs / Fed-batch 12')).toBeInTheDocument();
  });

  it('opens the command palette from the search trigger', () => {
    render(<SiteHeader />);

    const trigger = screen.getByRole('button', { name: /Search/ });
    expect(trigger).toHaveTextContent('⌘ + K');

    fireEvent.click(trigger);
    expect(mocks.openModal).toHaveBeenCalledWith('search');
  });
});
