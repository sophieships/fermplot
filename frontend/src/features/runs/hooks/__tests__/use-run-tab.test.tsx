import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { inRouter, routerAt } from '@/__tests__/memory-router';
import type { RunTab } from '@/features/runs/lib/run-detail-tabs';
import { useRunTab } from '../use-run-tab';

async function tabHook(query = '', landingTab: RunTab | null = 'data') {
  const router = await routerAt(query ? `/runs/run-1?${query}` : '/runs/run-1');
  const { result } = renderHook(() => useRunTab('run-1', landingTab), {
    wrapper: inRouter(router),
  });
  return { tab: result, router };
}

async function activeTab(query = '', landingTab: RunTab | null = 'data') {
  return (await tabHook(query, landingTab)).tab.current.activeTab;
}

describe('useRunTab', () => {
  it('reads the tab from the URL and falls back to the landing tab', async () => {
    expect(await activeTab('tab=quality')).toBe('quality');
    expect(await activeTab('tab=overview')).toBe('overview');
    expect(await activeTab('tab=invented')).toBe('data');
    expect(await activeTab()).toBe('data');
    expect(await activeTab('', 'overview')).toBe('overview');
  });

  it('writes the chosen tab beside the rest of the query, without a history entry', async () => {
    const { tab, router } = await tabHook('preset=process');

    act(() => tab.current.selectTab('quality'));

    await waitFor(() =>
      expect(router.state.location.href).toBe('/runs/run-1?preset=process&tab=quality')
    );
    expect(router.history.length).toBe(1);
  });

  it('leaves the landing tab unsaid and names every other tab', async () => {
    const { tab, router } = await tabHook('tab=quality');

    act(() => tab.current.selectTab('data'));
    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-1'));

    act(() => tab.current.selectTab('overview'));
    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-1?tab=overview'));
  });

  it('keeps the tab the run opened on when the run later gains data', async () => {
    const router = await routerAt('/runs/run-1');
    const { result, rerender } = renderHook(
      ({ landingTab }: { landingTab: RunTab | null }) => useRunTab('run-1', landingTab),
      { initialProps: { landingTab: 'overview' as RunTab | null }, wrapper: inRouter(router) }
    );

    rerender({ landingTab: 'data' });

    expect(result.current.activeTab).toBe('overview');
  });
});
