import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { type AppRouter, inRouter, routerAt } from '@/__tests__/memory-router';
import { useRunsFilters } from '../use-runs-filters';

async function filtersAt(search = '') {
  const router = await routerAt(search ? `/runs?${search}` : '/runs');
  return { ...renderHook(() => useRunsFilters(), { wrapper: inRouter(router) }), router };
}

function query(router: AppRouter): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(router.state.location.searchStr));
}

async function openFromOutside(router: AppRouter, href: string) {
  await act(async () => {
    await router.navigate({ href });
  });
}

afterEach(() => vi.useRealTimers());

describe('useRunsFilters facet passthrough', () => {
  it('drops a pending URL write when the URL changes from outside', async () => {
    vi.useFakeTimers();
    const { result, router } = await filtersAt();

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await openFromOutside(router, '/runs?program=Upstream');

    expect(result.current.filters).toMatchObject({ program: 'Upstream', searchQuery: '' });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    expect(router.state.location.href).toBe('/runs?program=Upstream');
  });

  it('round-trips the scale filter between the URL and the filter state', async () => {
    vi.useFakeTimers();
    const { result, router } = await filtersAt('scale_l=250');

    expect(result.current.filters.scaleL).toBe('250');
    expect(result.current.hasActiveFilters).toBe(true);

    act(() => result.current.updateFilters({ scaleL: '2000' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(299);
    });
    expect(query(router)).toEqual({ scale_l: '250' });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(query(router)).toEqual({ scale_l: '2000' });
  });

  describe('page', () => {
    it('starts the result set over when a filter changes, without a history entry', async () => {
      vi.useFakeTimers();
      const { result, router } = await filtersAt('page=4');
      expect(result.current.page).toBe(4);

      act(() => result.current.updateFilters({ program: 'Upstream' }));

      expect(result.current.page).toBe(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(300);
      });
      expect(query(router)).toEqual({ program: 'Upstream' });
      expect(router.history.length).toBe(1);
    });

    it('drops a pending filter write rather than letting it undo the page', async () => {
      vi.useFakeTimers();
      const { result, router } = await filtersAt();

      act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
      act(() => result.current.setPage(3));

      expect(router.state.location.href).toBe('/runs?search=ferm&page=3');
      await act(async () => {
        await vi.advanceTimersByTimeAsync(400);
      });
      expect(router.state.location.href).toBe('/runs?search=ferm&page=3');
      expect(router.history.length).toBe(2);
    });
  });

  it('does not clobber typed filters with the URL it just wrote itself', async () => {
    vi.useFakeTimers();
    const { result, router } = await filtersAt();

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(router.state.location.href).toBe('/runs?search=ferm');

    act(() => result.current.updateFilters({ searchQuery: 'fermentation' }));

    expect(result.current.filters.searchQuery).toBe('fermentation');
  });
});
