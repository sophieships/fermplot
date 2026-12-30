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
  it('reads the palette facet params from the URL', async () => {
    const { result } = await filtersAt(
      'program=Upstream&site=Basel&organism=E.+coli&product=mAb-1&campaign=C-7&status=completed'
    );

    expect(result.current.filters).toMatchObject({
      program: 'Upstream',
      site: 'Basel',
      organism: 'E. coli',
      product: 'mAb-1',
      campaign: 'C-7',
      status: ['completed'],
    });
  });

  it.each(['organism', 'product', 'campaign'])(
    'counts a lone %s param as an active filter',
    async (param) => {
      const { result } = await filtersAt(`${param}=Something`);

      expect(result.current.hasActiveFilters).toBe(true);
    }
  );

  it('writes the facet params back to the URL and clears them', async () => {
    vi.useFakeTimers();
    const { result, router } = await filtersAt('organism=E.+coli');

    act(() => result.current.updateFilters({ product: 'mAb-1', campaign: 'C-7' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(query(router)).toEqual({
      organism: 'E. coli',
      product: 'mAb-1',
      campaign: 'C-7',
    });

    act(() => result.current.clearFilters());
    expect(result.current.filters).toMatchObject({ organism: '', product: '', campaign: '' });
    expect(router.state.location.href).toBe('/runs');
    expect(router.history.length).toBe(1);
  });

  it('round-trips experiment_id between the URL and the filter state', async () => {
    vi.useFakeTimers();
    const experimentId = 'ffffffff-1111-4222-8333-444444444444';
    const { result, router } = await filtersAt(`experiment_id=${experimentId}`);

    expect(result.current.filters.experimentId).toBe(experimentId);
    expect(result.current.hasActiveFilters).toBe(true);

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(query(router)).toEqual({
      experiment_id: experimentId,
      search: 'ferm',
    });

    act(() => result.current.clearFilters());
    expect(result.current.filters.experimentId).toBe('');
    expect(router.state.location.href).toBe('/runs');
  });

  it.each(['not-a-uuid', 'ffffffff-1111-4222-8333', ''])(
    'ignores the malformed experiment_id %o',
    async (value) => {
      const { result } = await filtersAt(`experiment_id=${value}`);

      expect(result.current.filters.experimentId).toBe('');
      expect(result.current.hasActiveFilters).toBe(false);
    }
  );

  it('re-reads the filters when the URL changes underneath a mounted view', async () => {
    const { result, router } = await filtersAt();
    expect(result.current.filters.program).toBe('');

    await openFromOutside(router, '/runs?program=Upstream');

    expect(result.current.filters.program).toBe('Upstream');
    expect(result.current.hasActiveFilters).toBe(true);
  });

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

  it.each(['big', '0', '-5', ''])('ignores the non-numeric scale %o', async (value) => {
    const { result } = await filtersAt(`scale_l=${value}`);

    expect(result.current.filters.scaleL).toBe('');
    expect(result.current.hasActiveFilters).toBe(false);
  });

  describe('page', () => {
    it('reads the page from the URL', async () => {
      const { result } = await filtersAt('page=3&program=Upstream');

      expect(result.current.page).toBe(3);
    });

    it.each(['abc', '0', '-2', '1.5'])('falls back to the first page for %o', async (value) => {
      const { result } = await filtersAt(`page=${value}`);

      expect(result.current.page).toBe(1);
    });

    it('pushes the page onto the URL beside the filters, and leaves page 1 unsaid', async () => {
      const { result, router } = await filtersAt('program=Upstream');

      act(() => result.current.setPage(2));

      expect(result.current.page).toBe(2);
      expect(query(router)).toEqual({ program: 'Upstream', page: '2' });
      expect(router.history.length).toBe(2);

      act(() => result.current.setPage(1));

      expect(router.state.location.href).toBe('/runs?program=Upstream');
      expect(router.history.length).toBe(3);
    });

    it('replaces rather than pushes when the list corrects a page past the end', async () => {
      const { result, router } = await filtersAt('page=99&program=Upstream');

      act(() => result.current.correctPage(2));

      expect(result.current.page).toBe(2);
      expect(query(router)).toEqual({ program: 'Upstream', page: '2' });
      expect(router.history.length).toBe(1);
    });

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

    it('clears the filters without a history entry', async () => {
      const { result, router } = await filtersAt('program=Upstream&page=3');

      act(() => result.current.clearFilters());

      expect(router.state.location.href).toBe('/runs');
      expect(router.history.length).toBe(1);
    });

    it('follows the page the back button restores', async () => {
      const { result, router } = await filtersAt();
      expect(result.current.page).toBe(1);

      await openFromOutside(router, '/runs?page=2');

      expect(result.current.page).toBe(2);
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

    it('keeps both page callbacks stable across renders', async () => {
      const { result, rerender } = await filtersAt();
      const { setPage, correctPage } = result.current;

      rerender();

      expect(result.current.setPage).toBe(setPage);
      expect(result.current.correctPage).toBe(correctPage);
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
