import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DashboardPage from '../page';
import { toast } from '@/__tests__/toast-mock';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

vi.mock('@/features/dashboard/components/widget-registry', () => {
  const stub = (label: string) => {
    function StubWidget() {
      return <div>{label}</div>;
    }
    return StubWidget;
  };
  return {
    WIDGET_WIDTH_CLASS: { full: 'basis-full', half: 'basis-1/2' },
    WIDGET_REGISTRY: {
      stats: { id: 'stats', component: stub('stats body'), title: 'Key metrics', width: 'full' },
      usage_chart: {
        id: 'usage_chart',
        component: stub('usage body'),
        title: 'System usage',
        width: 'half',
      },
      recent_activity: {
        id: 'recent_activity',
        component: stub('activity body'),
        title: 'Recent activity',
        width: 'half',
      },
      quick_actions: {
        id: 'quick_actions',
        component: stub('actions body'),
        title: 'Quick actions',
        width: 'half',
      },
    },
    DEFAULT_LAYOUT: ['stats', 'usage_chart', 'recent_activity', 'quick_actions'],
  };
});

const storage = {
  getItem: vi.mocked(localStorage.getItem),
  setItem: vi.mocked(localStorage.setItem),
};

const STORED_ORDER = ['quick_actions', 'stats', 'usage_chart', 'recent_activity'];
const DEFAULT_ORDER = ['stats', 'usage_chart', 'recent_activity', 'quick_actions'];

function widgetOrder(): string[] {
  return screen
    .getAllByTestId(/^widget-/)
    .map((node) => node.dataset.testid?.replace('widget-', '') ?? '');
}

async function renderDashboard() {
  const user = userEvent.setup();
  render(<DashboardPage />);
  await waitFor(() => expect(screen.getByText('stats body')).toBeInTheDocument());
  return user;
}

beforeEach(() => {
  vi.clearAllMocks();
  storage.getItem.mockReturnValue(JSON.stringify(STORED_ORDER));
});

describe('DashboardPage edit mode', () => {
  it('shows a handle per widget once editing starts', async () => {
    const user = await renderDashboard();

    expect(screen.queryByRole('button', { name: 'Move Key metrics' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Customize/ }));

    for (const name of ['Key metrics', 'System usage', 'Recent activity', 'Quick actions']) {
      expect(screen.getByRole('button', { name: `Move ${name}` })).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: /Cancel/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Done/ })).toBeInTheDocument();
  });

  it('offers an undo that puts the layout back after a reset', async () => {
    const user = await renderDashboard();

    await user.click(screen.getByRole('button', { name: /Customize/ }));
    await user.click(screen.getByRole('button', { name: /Reset layout/ }));

    expect(widgetOrder()).toEqual(DEFAULT_ORDER);
    expect(storage.setItem).toHaveBeenCalledWith(
      'dashboard-layout-v2',
      JSON.stringify(DEFAULT_ORDER)
    );

    const [message, options] = toast.mock.calls[0] as [
      string,
      { action: { onClick: () => void } },
    ];
    expect(message).toBe('Layout reset');

    act(() => options.action.onClick());

    expect(widgetOrder()).toEqual(STORED_ORDER);
  });

  it('restores the layout of the moment editing opened when cancelled', async () => {
    const user = await renderDashboard();

    await user.click(screen.getByRole('button', { name: /Customize/ }));
    await user.click(screen.getByRole('button', { name: /Reset layout/ }));
    expect(widgetOrder()).toEqual(DEFAULT_ORDER);

    await user.click(screen.getByRole('button', { name: /Cancel/ }));

    expect(widgetOrder()).toEqual(STORED_ORDER);
    expect(screen.queryByRole('button', { name: 'Move Key metrics' })).not.toBeInTheDocument();
  });

  it('keeps the layout when editing finishes', async () => {
    const user = await renderDashboard();

    await user.click(screen.getByRole('button', { name: /Customize/ }));
    await user.click(screen.getByRole('button', { name: /Reset layout/ }));
    await user.click(screen.getByRole('button', { name: /Done/ }));

    expect(widgetOrder()).toEqual(DEFAULT_ORDER);
    expect(screen.queryByRole('button', { name: /Cancel/ })).not.toBeInTheDocument();
  });
});
