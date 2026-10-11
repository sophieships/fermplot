import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SiteHeader } from '../site-header';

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

function trail(): HTMLElement {
  return screen.getByRole('navigation', { name: 'breadcrumb' });
}

describe('SiteHeader breadcrumbs', () => {
  beforeEach(() => {
    routeMock.pathname = '/runs';
    breadcrumbMock.override = null;
  });

  it('shows the route as a single crumb', () => {
    render(<SiteHeader />);

    expect(within(trail()).getByText('Runs')).toHaveAttribute('aria-current', 'page');
    expect(trail().querySelectorAll('a')).toHaveLength(0);
  });

  it('links the parent of a nested route', () => {
    routeMock.pathname = '/data-library/metrics';
    render(<SiteHeader />);

    expect(within(trail()).getByRole('link', { name: 'Data library' })).toHaveAttribute(
      'href',
      '/data-library'
    );
    expect(within(trail()).getByText('Metrics')).toHaveAttribute('aria-current', 'page');
  });

  it('names Compare alone, as the sidebar lists it', () => {
    routeMock.pathname = '/analytics/compare';
    render(<SiteHeader />);

    expect(within(trail()).getByText('Compare')).toHaveAttribute('aria-current', 'page');
    expect(trail().querySelectorAll('a')).toHaveLength(0);
  });

  it('shows the run name once the run page publishes it', () => {
    routeMock.pathname = '/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
    breadcrumbMock.override = 'Fed-batch 12';
    render(<SiteHeader />);

    expect(within(trail()).getByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs');
    expect(within(trail()).getByText('Fed-batch 12')).toHaveAttribute('aria-current', 'page');
  });

  it('marks exactly one crumb as the current page', () => {
    routeMock.pathname = '/data-library/metrics';
    render(<SiteHeader />);

    expect(trail().querySelectorAll('[aria-current="page"]')).toHaveLength(1);
  });
});

describe('SiteHeader search', () => {
  beforeEach(() => {
    routeMock.pathname = '/runs';
    breadcrumbMock.override = null;
  });

  it('opens the command palette from the search trigger', () => {
    render(<SiteHeader />);

    const trigger = screen.getByRole('button', { name: /Search/ });
    expect(trigger).toHaveTextContent('⌘ + K');

    fireEvent.click(trigger);
    expect(mocks.openModal).toHaveBeenCalledWith('search');
  });
});
