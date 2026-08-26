import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mockReplace = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: vi.fn() }),
  usePathname: () => '/analytics/compare',
  useSearchParams: () => mockSearchParams,
}));

import { useComparisonParams } from '../hooks/use-comparison-params';

/**
 * The URL *is* the state of this screen, so what it does with a query string is behaviour.
 *
 * Two rules run through all of it: every default is written as absence, so the shortest
 * URL is the default view and a link carries only what the reader changed; and anything a
 * hand-edited or stale URL says that the app no longer understands falls back rather than
 * failing the page.
 */
function params(query = '') {
  mockSearchParams = new URLSearchParams(query);
  return renderHook(() => useComparisonParams()).result;
}

beforeEach(() => {
  vi.clearAllMocks();
  mockSearchParams = new URLSearchParams();
});

describe('reading the URL', () => {
  it('reads the view mode, and treats anything it does not know as the default', () => {
    expect(params('view=overlay').current.viewMode).toBe('overlay');
    expect(params('view=grid').current.viewMode).toBe('grid');
    expect(params('view=sideways').current.viewMode).toBe('grid');
    expect(params().current.viewMode).toBe('grid');
  });

  // Strict is the default because a cohort's whole promise is that the panels compare.
  it('reads unit reconciliation, and defaults to strict', () => {
    expect(params('units=warn').current.units).toBe('warn');
    expect(params('units=strict').current.units).toBe('strict');
    expect(params('units=loose').current.units).toBe('strict');
    expect(params().current.units).toBe('strict');
  });

  it('drops blanks and duplicates from the run list, keeping the reader’s order', () => {
    expect(params('runs=b,,a, b ,a').current.selectedRunIds).toEqual(['b', 'a']);
  });

  it('tells an empty metric list from no metric list at all', () => {
    // No `?metrics=` means "follow the preset"; an empty one means the reader removed
    // every chip, which is a different screen and must not silently re-add the preset.
    expect(params('runs=a').current.selectedMetrics).toBeNull();
    expect(params('metrics=').current.selectedMetrics).toEqual([]);
    expect(params('metrics=ph,ph,od_600').current.selectedMetrics).toEqual(['ph', 'od_600']);
  });
});

describe('writing the URL', () => {
  it('writes a non-default view and removes it again on the way back', () => {
    const overlay = params('runs=a,b');
    act(() => overlay.current.setViewMode('overlay'));
    expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?runs=a%2Cb&view=overlay');

    const grid = params('runs=a,b&view=overlay');
    act(() => grid.current.setViewMode('grid'));
    expect(mockReplace).toHaveBeenLastCalledWith('/analytics/compare?runs=a%2Cb');
  });

  it('writes warn units and omits strict', () => {
    const warn = params('runs=a,b');
    act(() => warn.current.setUnits('warn'));
    expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('units=warn'));

    const strict = params('runs=a,b&units=warn');
    act(() => strict.current.setUnits('strict'));
    expect(mockReplace).toHaveBeenLastCalledWith(expect.not.stringContaining('units='));
  });

  // The last cohort out of the URL is the bare path, not `?runs=`.
  it('leaves the bare path behind when the last run is removed', () => {
    const one = params('runs=a');
    act(() => one.current.removeRun('a'));

    expect(mockReplace).toHaveBeenCalledWith('/analytics/compare');
  });

  it('pins the metrics a reader picked, and stands "show all" down', () => {
    const result = params('runs=a,b&all=1');
    act(() => result.current.setMetrics(['ph', 'ph', 'od_600']));

    const written = mockReplace.mock.calls[0][0] as string;
    expect(written).toContain('metrics=ph%2Cod_600');
    expect(written).not.toContain('all=');
  });

  // Choosing a preset is choosing its metrics, so a pinned list cannot outlive it.
  it('clears a pinned metric list when a preset is chosen', () => {
    const result = params('runs=a,b&metrics=ph&all=1');
    act(() => result.current.setPreset('metabolites'));

    const written = mockReplace.mock.calls[0][0] as string;
    expect(written).toContain('preset=metabolites');
    expect(written).not.toContain('metrics=');
    expect(written).not.toContain('all=');
  });
});
