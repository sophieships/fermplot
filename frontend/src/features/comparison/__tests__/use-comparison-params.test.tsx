import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { inRouter, routerAt } from '@/__tests__/memory-router';
import { useComparisonParams } from '../hooks/use-comparison-params';

async function open(query = '') {
  const router = await routerAt(query ? `/analytics/compare?${query}` : '/analytics/compare');
  const opened = router.state.location.href;
  const { result } = renderHook(() => useComparisonParams(), { wrapper: inRouter(router) });
  return {
    params: result,
    router,
    written: async () => {
      await waitFor(() => expect(router.state.location.href).not.toBe(opened));
      return router.state.location.href;
    },
  };
}

async function read(query = '') {
  return (await open(query)).params.current;
}

describe('reading the URL', () => {
  it('reads the view mode, and treats anything it does not know as the default', async () => {
    expect((await read('view=overlay')).viewMode).toBe('overlay');
    expect((await read('view=grid')).viewMode).toBe('grid');
    expect((await read('view=sideways')).viewMode).toBe('grid');
    expect((await read()).viewMode).toBe('grid');
  });

  it('reads unit reconciliation, and defaults to strict', async () => {
    expect((await read('units=warn')).units).toBe('warn');
    expect((await read('units=strict')).units).toBe('strict');
    expect((await read('units=loose')).units).toBe('strict');
    expect((await read()).units).toBe('strict');
  });

  it('drops blanks and duplicates from the run list, keeping the reader’s order', async () => {
    expect((await read('runs=b,,a, b ,a')).selectedRunIds).toEqual(['b', 'a']);
  });

  it('tells an empty metric list from no metric list at all', async () => {
    expect((await read('runs=a')).selectedMetrics).toBeNull();
    expect((await read('metrics=')).selectedMetrics).toEqual([]);
    expect((await read('metrics=ph,ph,od_600')).selectedMetrics).toEqual(['ph', 'od_600']);
  });
});

describe('writing the URL', () => {
  it('clears the inactive treatment mode when leaving clock time', async () => {
    const page = await open('runs=a,b&group=treatment&align=clock');
    act(() => page.params.current.setAlignment('elapsed'));
    expect(await page.written()).toBe('/analytics/compare?runs=a%2Cb&align=elapsed');
    expect(page.params.current.group).toBe('run');
  });

  it('writes a non-default view and removes it again on the way back', async () => {
    const overlay = await open('runs=a,b');
    act(() => overlay.params.current.setViewMode('overlay'));
    expect(await overlay.written()).toBe('/analytics/compare?runs=a%2Cb&view=overlay');
    expect(overlay.router.history.length).toBe(1);

    const grid = await open('runs=a,b&view=overlay');
    act(() => grid.params.current.setViewMode('grid'));
    expect(await grid.written()).toBe('/analytics/compare?runs=a%2Cb');
  });

  it('writes warn units and omits strict', async () => {
    const warn = await open('runs=a,b');
    act(() => warn.params.current.setUnits('warn'));
    expect(await warn.written()).toContain('units=warn');

    const strict = await open('runs=a,b&units=warn');
    act(() => strict.params.current.setUnits('strict'));
    expect(await strict.written()).not.toContain('units=');
  });

  it('leaves the bare path behind when the last run is removed', async () => {
    const one = await open('runs=a');
    act(() => one.params.current.removeRun('a'));

    expect(await one.written()).toBe('/analytics/compare');
  });

  it('pins the metrics a reader picked, and stands "show all" down', async () => {
    const page = await open('runs=a,b&all=1');
    act(() => page.params.current.setMetrics(['ph', 'ph', 'od_600']));

    const href = await page.written();
    expect(href).toContain('metrics=ph%2Cod_600');
    expect(href).not.toContain('all=');
  });

  it('clears a pinned metric list when a preset is chosen', async () => {
    const page = await open('runs=a,b&metrics=ph&all=1');
    act(() => page.params.current.setPreset('metabolites'));

    const href = await page.written();
    expect(href).toContain('preset=metabolites');
    expect(href).not.toContain('metrics=');
    expect(href).not.toContain('all=');
  });
});

it('restores diagnostic selection and clears its pinned snapshot when quality changes', async () => {
  const snapshot = JSON.stringify({
    series_representation: 'acquisition-v1' as const,
    input_revisions: [{ run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', data_revision: '0' }],
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
  });
  const page = await open(`invalidated=1&snapshot=${encodeURIComponent(snapshot)}`);
  expect(page.params.current.showInvalidated).toBe(true);
  act(() => page.params.current.setShowInvalidated(false));
  expect(await page.written()).toBe('/analytics/compare');
});
