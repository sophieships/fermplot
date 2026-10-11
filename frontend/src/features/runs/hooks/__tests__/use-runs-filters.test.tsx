import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useRunsFilters } from '../use-runs-filters';

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  searchParams: new URLSearchParams(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mocks.replace, push: mocks.push }),
  usePathname: () => '/runs',
  useSearchParams: () => mocks.searchParams,
}));

function lastReplacedParams(): URLSearchParams {
  const url = mocks.replace.mock.lastCall?.[0] as string;
  return new URLSearchParams(url.split('?')[1] ?? '');
}

function lastPushedParams(): URLSearchParams {
  const url = mocks.push.mock.lastCall?.[0] as string;
  return new URLSearchParams(url.split('?')[1] ?? '');
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.searchParams = new URLSearchParams();
});

afterEach(() => vi.useRealTimers());

describe('useRunsFilters facet passthrough', () => {
  it('reads the palette facet params from the URL', () => {
    mocks.searchParams = new URLSearchParams(
      'program=Upstream&site=Basel&organism=E.+coli&product=mAb-1&campaign=C-7&status=completed'
    );

    const { result } = renderHook(() => useRunsFilters());

    expect(result.current.filters).toMatchObject({
      program: 'Upstream',
      site: 'Basel',
      organism: 'E. coli',
      product: 'mAb-1',
      campaign: 'C-7',
      status: ['completed'],
    });
  });

  it.each([
    'organism',
    'product',
    'campaign',
  ])('counts a lone %s param as an active filter', (param) => {
    mocks.searchParams = new URLSearchParams(`${param}=Something`);

    const { result } = renderHook(() => useRunsFilters());

    expect(result.current.hasActiveFilters).toBe(true);
  });

  it('writes the facet params back to the URL and clears them', async () => {
    vi.useFakeTimers();
    mocks.searchParams = new URLSearchParams('organism=E.+coli');

    const { result } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ product: 'mAb-1', campaign: 'C-7' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(Object.fromEntries(lastReplacedParams())).toEqual({
      organism: 'E. coli',
      product: 'mAb-1',
      campaign: 'C-7',
    });

    act(() => result.current.clearFilters());
    expect(result.current.filters).toMatchObject({ organism: '', product: '', campaign: '' });
    expect(mocks.replace).toHaveBeenLastCalledWith('/runs');
  });

  it('round-trips experiment_id between the URL and the filter state', async () => {
    vi.useFakeTimers();
    const experimentId = 'ffffffff-1111-4222-8333-444444444444';
    mocks.searchParams = new URLSearchParams(`experiment_id=${experimentId}`);

    const { result } = renderHook(() => useRunsFilters());
    expect(result.current.filters.experimentId).toBe(experimentId);
    expect(result.current.hasActiveFilters).toBe(true);

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(Object.fromEntries(lastReplacedParams())).toEqual({
      experiment_id: experimentId,
      search: 'ferm',
    });

    act(() => result.current.clearFilters());
    expect(result.current.filters.experimentId).toBe('');
    expect(mocks.replace).toHaveBeenLastCalledWith('/runs');
  });

  it.each([
    'not-a-uuid',
    'ffffffff-1111-4222-8333',
    '',
  ])('ignores the malformed experiment_id %o', (value) => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${value}`);

    const { result } = renderHook(() => useRunsFilters());

    expect(result.current.filters.experimentId).toBe('');
    expect(result.current.hasActiveFilters).toBe(false);
  });

  it('re-reads the filters when the URL changes underneath a mounted view', () => {
    const { result, rerender } = renderHook(() => useRunsFilters());
    expect(result.current.filters.program).toBe('');

    mocks.searchParams = new URLSearchParams('program=Upstream');
    rerender();

    expect(result.current.filters.program).toBe('Upstream');
    expect(result.current.hasActiveFilters).toBe(true);
  });

  it('drops a pending URL write when the URL changes from outside', async () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    mocks.searchParams = new URLSearchParams('program=Upstream');
    rerender();

    expect(result.current.filters).toMatchObject({ program: 'Upstream', searchQuery: '' });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    expect(mocks.replace).not.toHaveBeenCalled();
  });

  it('round-trips the scale filter between the URL and the filter state', async () => {
    vi.useFakeTimers();
    mocks.searchParams = new URLSearchParams('scale_l=250');

    const { result } = renderHook(() => useRunsFilters());
    expect(result.current.filters.scaleL).toBe('250');
    expect(result.current.hasActiveFilters).toBe(true);

    act(() => result.current.updateFilters({ scaleL: '2000' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(299);
    });
    expect(mocks.replace).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(Object.fromEntries(lastReplacedParams())).toEqual({ scale_l: '2000' });
  });

  it.each(['big', '0', '-5', ''])('ignores the non-numeric scale %o', (value) => {
    mocks.searchParams = new URLSearchParams(`scale_l=${value}`);

    const { result } = renderHook(() => useRunsFilters());

    expect(result.current.filters.scaleL).toBe('');
    expect(result.current.hasActiveFilters).toBe(false);
  });

  describe('page', () => {
    it('reads the page from the URL', () => {
      mocks.searchParams = new URLSearchParams('page=3&program=Upstream');

      const { result } = renderHook(() => useRunsFilters());

      expect(result.current.page).toBe(3);
    });

    it.each(['abc', '0', '-2', '1.5'])('falls back to the first page for %o', (value) => {
      mocks.searchParams = new URLSearchParams(`page=${value}`);

      const { result } = renderHook(() => useRunsFilters());

      expect(result.current.page).toBe(1);
    });

    it('pushes the page onto the URL beside the filters, and leaves page 1 unsaid', () => {
      mocks.searchParams = new URLSearchParams('program=Upstream');
      const { result } = renderHook(() => useRunsFilters());

      act(() => result.current.setPage(2));

      expect(result.current.page).toBe(2);
      expect(Object.fromEntries(lastPushedParams())).toEqual({
        program: 'Upstream',
        page: '2',
      });
      expect(mocks.replace).not.toHaveBeenCalled();

      act(() => result.current.setPage(1));

      expect(mocks.push).toHaveBeenLastCalledWith('/runs?program=Upstream');
    });

    it('replaces rather than pushes when the list corrects a page past the end', () => {
      mocks.searchParams = new URLSearchParams('page=99&program=Upstream');
      const { result } = renderHook(() => useRunsFilters());

      act(() => result.current.correctPage(2));

      expect(result.current.page).toBe(2);
      expect(Object.fromEntries(lastReplacedParams())).toEqual({
        program: 'Upstream',
        page: '2',
      });
      expect(mocks.push).not.toHaveBeenCalled();
    });

    it('starts the result set over when a filter changes, without a history entry', async () => {
      vi.useFakeTimers();
      mocks.searchParams = new URLSearchParams('page=4');
      const { result } = renderHook(() => useRunsFilters());
      expect(result.current.page).toBe(4);

      act(() => result.current.updateFilters({ program: 'Upstream' }));

      expect(result.current.page).toBe(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(300);
      });
      expect(Object.fromEntries(lastReplacedParams())).toEqual({ program: 'Upstream' });
      expect(mocks.push).not.toHaveBeenCalled();
    });

    it('clears the filters without a history entry', () => {
      mocks.searchParams = new URLSearchParams('program=Upstream&page=3');
      const { result } = renderHook(() => useRunsFilters());

      act(() => result.current.clearFilters());

      expect(mocks.replace).toHaveBeenLastCalledWith('/runs');
      expect(mocks.push).not.toHaveBeenCalled();
    });

    it('follows the page the back button restores', () => {
      const { result, rerender } = renderHook(() => useRunsFilters());
      expect(result.current.page).toBe(1);

      mocks.searchParams = new URLSearchParams('page=2');
      rerender();

      expect(result.current.page).toBe(2);
    });

    it('drops a pending filter write rather than letting it undo the page', async () => {
      vi.useFakeTimers();
      const { result } = renderHook(() => useRunsFilters());

      act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
      act(() => result.current.setPage(3));

      expect(mocks.push).toHaveBeenLastCalledWith('/runs?search=ferm&page=3');
      await act(async () => {
        await vi.advanceTimersByTimeAsync(400);
      });
      expect(mocks.push).toHaveBeenLastCalledWith('/runs?search=ferm&page=3');
      expect(mocks.replace).not.toHaveBeenCalled();
    });

    it('keeps both page callbacks stable across renders', () => {
      const { result, rerender } = renderHook(() => useRunsFilters());
      const { setPage, correctPage } = result.current;

      rerender();

      expect(result.current.setPage).toBe(setPage);
      expect(result.current.correctPage).toBe(correctPage);
    });
  });

  it('does not clobber typed filters with the URL it just wrote itself', async () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(mocks.replace).toHaveBeenCalledWith('/runs?search=ferm');

    mocks.searchParams = new URLSearchParams('search=ferm');
    act(() => result.current.updateFilters({ searchQuery: 'fermentation' }));

    expect(result.current.filters.searchQuery).toBe('fermentation');
  });
});
