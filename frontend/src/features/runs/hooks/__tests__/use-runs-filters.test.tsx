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
    expect(result.current.hasActiveFilters).toBe(true);
  });

  it('writes the facet params back to the URL and clears them', async () => {
    mocks.searchParams = new URLSearchParams('organism=E.+coli');

    const { result } = renderHook(() => useRunsFilters());

    act(() => result.current.updateFilters({ product: 'mAb-1' }));
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith('/runs?organism=E.+coli&product=mAb-1')
    );

    act(() => result.current.clearFilters());
    expect(result.current.filters.organism).toBe('');
    expect(mocks.replace).toHaveBeenLastCalledWith('/runs');
  });
});
