import { IconChartBar, IconRoute2 } from '@tabler/icons-react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { NavGroup, type NavItem } from '@/components/nav-group';
import { SidebarProvider } from '@/components/ui/sidebar';

const items: NavItem[] = [
  { title: 'Runs', url: '/runs', icon: IconRoute2 },
  { title: 'Analytics', url: '/analytics', icon: IconChartBar },
];

function renderGroup(props: Partial<React.ComponentProps<typeof NavGroup>> = {}) {
  return render(
    <SidebarProvider>
      <NavGroup items={items} {...props} />
    </SidebarProvider>
  );
}

describe('NavGroup', () => {
  it('renders every item as a plain link', () => {
    renderGroup();

    expect(screen.getByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs');
    expect(screen.getByRole('link', { name: 'Analytics' })).toHaveAttribute('href', '/analytics');
    // Nothing to open: the group is flat, so no item is a disclosure.
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('labels the group when it is given a name, and nothing when it is not', () => {
    const { unmount } = renderGroup({ label: 'Analyze' });
    expect(screen.getByText('Analyze')).toBeInTheDocument();
    unmount();

    renderGroup();
    expect(screen.queryByText('Analyze')).not.toBeInTheDocument();
  });

  it('marks the active item, and only it', () => {
    renderGroup({ activeUrl: '/analytics' });

    expect(screen.getByRole('link', { name: 'Analytics' })).toHaveAttribute('data-active', 'true');
    expect(screen.getByRole('link', { name: 'Runs' })).toHaveAttribute('data-active', 'false');
  });

  it('renders a leaf count as a status badge beside the link', () => {
    renderGroup({ items: [{ ...items[0], badge: 3 }] });

    expect(screen.getByRole('status', { name: '3 pending' })).toHaveTextContent('3');
    // The badge sits beside the link, not inside it: the link keeps its plain name.
    expect(screen.getByRole('link', { name: 'Runs' })).toBeInTheDocument();
  });

  it('caps a large count at 99+', () => {
    renderGroup({ items: [{ ...items[0], badge: 120 }] });

    expect(screen.getByRole('status')).toHaveTextContent('99+');
  });

  it('renders nothing for zero or an unknown count', () => {
    const { unmount } = renderGroup({ items: [{ ...items[0], badge: 0 }] });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    unmount();

    renderGroup({ items: [{ ...items[0], badge: null }] });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
