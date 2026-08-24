import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SidebarProvider } from '@/components/ui/sidebar';
import { NavMain } from '../nav-main';

function renderNav(badge: number | null | undefined) {
  return render(
    <SidebarProvider>
      <NavMain items={[{ title: 'Access requests', url: '/admin/access-requests', badge }]} />
    </SidebarProvider>
  );
}

describe('NavMain item shapes', () => {
  it('renders an item without children as a plain link, not a disclosure', () => {
    render(
      <SidebarProvider>
        <NavMain items={[{ title: 'Runs', url: '/runs' }]} />
      </SidebarProvider>
    );

    expect(screen.getByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs');
    expect(screen.queryByRole('button', { name: 'Runs' })).not.toBeInTheDocument();
  });

  it('renders a group as a disclosure over its children', () => {
    render(
      <SidebarProvider>
        <NavMain
          items={[
            {
              title: 'Analytics',
              url: '/analytics',
              isActive: true,
              items: [
                { title: 'Overview', url: '/analytics' },
                { title: 'Compare', url: '/analytics/compare' },
              ],
            },
          ]}
        />
      </SidebarProvider>
    );

    expect(screen.getByRole('button', { name: 'Analytics' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Compare' })).toHaveAttribute(
      'href',
      '/analytics/compare'
    );
  });
});

describe('NavMain badges', () => {
  it('renders a leaf item count as a status badge', () => {
    renderNav(3);
    expect(screen.getByRole('status', { name: '3 pending' })).toHaveTextContent('3');
    // The badge sits beside the link, not inside it: the link keeps its plain name.
    expect(screen.getByRole('link', { name: 'Access requests' })).toBeInTheDocument();
  });

  it('caps a large count at 99+', () => {
    renderNav(120);
    expect(screen.getByRole('status')).toHaveTextContent('99+');
  });

  it('renders nothing for zero or an unknown count', () => {
    const { unmount } = renderNav(0);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    unmount();
    renderNav(null);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
