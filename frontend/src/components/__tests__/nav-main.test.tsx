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
