import { IconChartBar, IconRoute2 } from '@tabler/icons-react';
import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { NavGroup, type NavItem } from '@/components/nav-group';
import { SidebarProvider } from '@/components/ui/sidebar';

const items: NavItem[] = [
  { title: 'Runs', url: '/runs', icon: IconRoute2 },
  { title: 'Analytics', url: '/analytics', icon: IconChartBar },
];

function renderGroup(props: Partial<React.ComponentProps<typeof NavGroup>> = {}) {
  return renderAt(
    '/',
    <SidebarProvider>
      <NavGroup items={items} {...props} />
    </SidebarProvider>
  );
}

describe('NavGroup', () => {
  it('renders every item as a plain link', async () => {
    await renderGroup();

    expect(screen.getByRole('link', { name: 'Runs' })).toHaveAttribute('href', '/runs');
    expect(screen.getByRole('link', { name: 'Analytics' })).toHaveAttribute('href', '/analytics');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('labels the group when it is given a name, and nothing when it is not', async () => {
    const { unmount } = await renderGroup({ label: 'Analyze' });
    expect(screen.getByText('Analyze')).toBeInTheDocument();
    unmount();

    await renderGroup();
    expect(screen.queryByText('Analyze')).not.toBeInTheDocument();
  });

  it('marks the active item, and only it', async () => {
    await renderGroup({ activeUrl: '/analytics' });

    expect(screen.getByRole('link', { name: 'Analytics' })).toHaveAttribute('data-active', 'true');
    expect(screen.getByRole('link', { name: 'Runs' })).toHaveAttribute('data-active', 'false');
  });

  it('renders a leaf count as a status badge beside the link', async () => {
    await renderGroup({ items: [{ ...items[0], badge: 3 }] });

    expect(screen.getByRole('status', { name: '3 pending' })).toHaveTextContent('3');
    expect(screen.getByRole('link', { name: 'Runs' })).toBeInTheDocument();
  });

  it('caps a large count at 99+', async () => {
    await renderGroup({ items: [{ ...items[0], badge: 120 }] });

    expect(screen.getByRole('status')).toHaveTextContent('99+');
  });

  it('renders nothing for zero or an unknown count', async () => {
    const { unmount } = await renderGroup({ items: [{ ...items[0], badge: 0 }] });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    unmount();

    await renderGroup({ items: [{ ...items[0], badge: null }] });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
