import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useRunsFilters } from '../use-runs-filters';

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  searchParams: new URLSearchParams(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mocks.replace }),
  usePathname: () => '/runs',
  useSearchParams: () => mocks.searchParams,
}));

/** The params of the most recent `router.replace`, order-independently. */
function lastReplacedParams(): URLSearchParams {
  const url = mocks.replace.mock.lastCall?.[0] as string;
  return new URLSearchParams(url.split('?')[1] ?? '');
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.searchParams = new URLSearchParams();
});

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
      status: 'completed',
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
    mocks.searchParams = new URLSearchParams('organism=E.+coli');

    const { result } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ product: 'mAb-1', campaign: 'C-7' }));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalled());
    expect(Object.fromEntries(lastReplacedParams())).toEqual({
      organism: 'E. coli',
      product: 'mAb-1',
      campaign: 'C-7',
    });

    act(() => result.current.clearFilters());
    expect(result.current.filters).toMatchObject({ organism: '', product: '', campaign: '' });
    expect(mocks.replace).toHaveBeenLastCalledWith('/runs');
  });

  // The param name and the state key differ here, so a round trip is the only thing that
  // proves the two halves of the mapping agree.
  it('round-trips experiment_id between the URL and the filter state', async () => {
    const experimentId = 'ffffffff-1111-4222-8333-444444444444';
    mocks.searchParams = new URLSearchParams(`experiment_id=${experimentId}`);

    const { result } = renderHook(() => useRunsFilters());
    expect(result.current.filters.experimentId).toBe(experimentId);
    expect(result.current.hasActiveFilters).toBe(true);

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalled());
    expect(Object.fromEntries(lastReplacedParams())).toEqual({
      experiment_id: experimentId,
      search: 'ferm',
    });

    act(() => result.current.clearFilters());
    expect(result.current.filters.experimentId).toBe('');
    expect(mocks.replace).toHaveBeenLastCalledWith('/runs');
  });

  // A value the backend declares a UUID would 422 the whole list, and the error card that
  // replaces the view does not render the chip that would clear it.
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

  // A palette filter jump lands on /runs while /runs is already mounted, so the filters
  // have to follow the URL rather than the state seeded at mount.
  it('re-reads the filters when the URL changes underneath a mounted view', () => {
    const { result, rerender } = renderHook(() => useRunsFilters());
    expect(result.current.filters.program).toBe('');

    mocks.searchParams = new URLSearchParams('program=Upstream');
    rerender();

    expect(result.current.filters.program).toBe('Upstream');
    expect(result.current.hasActiveFilters).toBe(true);
  });

  // An armed debounced write closes over pre-navigation filters; letting it land after
  // an external navigation would silently undo that navigation.
  it('drops a pending URL write when the URL changes from outside', async () => {
    const { result, rerender } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    mocks.searchParams = new URLSearchParams('program=Upstream');
    rerender();

    expect(result.current.filters).toMatchObject({ program: 'Upstream', searchQuery: '' });
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(mocks.replace).not.toHaveBeenCalled();
  });

  // A scale bucket is a filter like any other, and one the URL has to carry: the runs
  // table shows the column, so a filtered list is a link worth sending (#538).
  it('round-trips the scale filter between the URL and the filter state', async () => {
    mocks.searchParams = new URLSearchParams('scale_l=250');

    const { result } = renderHook(() => useRunsFilters());
    expect(result.current.filters.scaleL).toBe('250');
    expect(result.current.hasActiveFilters).toBe(true);

    act(() => result.current.updateFilters({ scaleL: '2000' }));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalled());
    expect(Object.fromEntries(lastReplacedParams())).toEqual({ scale_l: '2000' });
  });

  // The value leaves as `scale_l_min`/`scale_l_max`, which the backend 422s unless both
  // are finite numbers -- and the error card that replaces the list hides the chip that
  // would clear it.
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

    it('writes the page to the URL beside the filters, and leaves page 1 unsaid', () => {
      mocks.searchParams = new URLSearchParams('program=Upstream');
      const { result } = renderHook(() => useRunsFilters());

      act(() => result.current.setPage(2));

      expect(result.current.page).toBe(2);
      expect(Object.fromEntries(lastReplacedParams())).toEqual({
        program: 'Upstream',
        page: '2',
      });

      act(() => result.current.setPage(1));

      expect(mocks.replace).toHaveBeenLastCalledWith('/runs?program=Upstream');
    });

    it('starts the result set over when a filter changes', async () => {
      mocks.searchParams = new URLSearchParams('page=4');
      const { result } = renderHook(() => useRunsFilters());
      expect(result.current.page).toBe(4);

      act(() => result.current.updateFilters({ program: 'Upstream' }));

      expect(result.current.page).toBe(1);
      await waitFor(() => expect(mocks.replace).toHaveBeenCalled());
      expect(Object.fromEntries(lastReplacedParams())).toEqual({ program: 'Upstream' });
    });

    it('follows the page the back button restores', () => {
      const { result, rerender } = renderHook(() => useRunsFilters());
      expect(result.current.page).toBe(1);

      mocks.searchParams = new URLSearchParams('page=2');
      rerender();

      expect(result.current.page).toBe(2);
    });

    it('drops a pending filter write rather than letting it undo the page', async () => {
      const { result } = renderHook(() => useRunsFilters());

      act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
      act(() => result.current.setPage(3));

      expect(mocks.replace).toHaveBeenLastCalledWith('/runs?search=ferm&page=3');
      await new Promise((resolve) => setTimeout(resolve, 400));
      expect(mocks.replace).toHaveBeenLastCalledWith('/runs?search=ferm&page=3');
    });

    it('keeps the same identity across renders, so a list effect can depend on it', () => {
      const { result, rerender } = renderHook(() => useRunsFilters());
      const first = result.current.setPage;

      rerender();

      expect(result.current.setPage).toBe(first);
    });
  });

  it('does not clobber typed filters with the URL it just wrote itself', async () => {
    const { result } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ searchQuery: 'ferm' }));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/runs?search=ferm'));

    mocks.searchParams = new URLSearchParams('search=ferm');
    act(() => result.current.updateFilters({ searchQuery: 'fermentation' }));

    expect(result.current.filters.searchQuery).toBe('fermentation');
  });
});
