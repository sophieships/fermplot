// @vitest-environment happy-dom
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_LAYOUT } from '@/components/dashboard/widget-registry';
import { useDashboardLayout } from '../use-dashboard-layout';

// features/runs/__tests__/setup.ts (wired in vitest.config.ts) mocks localStorage globally.
const storage = {
  getItem: vi.mocked(localStorage.getItem),
  setItem: vi.mocked(localStorage.setItem),
};

beforeEach(() => {
  vi.clearAllMocks();
  storage.getItem.mockReturnValue(null);
});

async function loadLayout() {
  const { result } = renderHook(() => useDashboardLayout());
  await waitFor(() => expect(result.current.isLoaded).toBe(true));
  return result;
}

describe('useDashboardLayout', () => {
  it('falls back to the default layout when nothing is stored', async () => {
    const result = await loadLayout();

    expect(storage.getItem).toHaveBeenCalledWith('dashboard-layout-v2');
    expect(result.current.layout).toEqual(DEFAULT_LAYOUT);
  });

  it('reads the v2 key and never consults the v1 one', async () => {
    storage.getItem.mockImplementation((key: string) =>
      key === 'dashboard-layout-v1' ? JSON.stringify(['quick_actions', 'stats']) : null
    );
    const result = await loadLayout();

    expect(result.current.layout).toEqual(DEFAULT_LAYOUT);
  });

  it('keeps the stored order, drops unknown ids, and appends missing ones', async () => {
    storage.getItem.mockReturnValue(
      JSON.stringify(['quick_actions', 'legacy_widget', 'stats', 'quick_actions'])
    );
    const result = await loadLayout();

    expect(result.current.layout).toEqual([
      'quick_actions',
      'stats',
      ...DEFAULT_LAYOUT.filter((id) => id !== 'quick_actions' && id !== 'stats'),
    ]);
  });

  it('rejects inherited object keys that are not registered widgets', async () => {
    storage.getItem.mockReturnValue(JSON.stringify(['toString', 'stats']));
    const result = await loadLayout();

    expect(result.current.layout).toEqual([
      'stats',
      ...DEFAULT_LAYOUT.filter((id) => id !== 'stats'),
    ]);
  });

  it('falls back to the default layout when the stored value is not an array', async () => {
    storage.getItem.mockReturnValue(JSON.stringify({ stats: true }));
    const result = await loadLayout();

    expect(result.current.layout).toEqual(DEFAULT_LAYOUT);
  });

  it('persists updates under the v2 key', async () => {
    const result = await loadLayout();

    act(() => {
      result.current.updateLayout(['stats', 'quick_actions', 'usage_chart', 'recent_activity']);
    });

    expect(storage.setItem).toHaveBeenCalledWith(
      'dashboard-layout-v2',
      JSON.stringify(['stats', 'quick_actions', 'usage_chart', 'recent_activity'])
    );
  });

  it('restores the default order on reset', async () => {
    storage.getItem.mockReturnValue(JSON.stringify(['quick_actions']));
    const result = await loadLayout();

    act(() => {
      result.current.resetLayout();
    });

    expect(result.current.layout).toEqual(DEFAULT_LAYOUT);
  });
});
