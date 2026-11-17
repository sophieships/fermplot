import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { RunTab } from '@/features/runs/lib/run-detail-tabs';
import { useRunTab } from '../use-run-tab';
import { navigation } from '@/__tests__/navigation-mock';

vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));

function tabHook(query = '', landingTab: RunTab | null = 'data') {
  navigation.search = query;
  return renderHook(() => useRunTab('run-1', landingTab)).result;
}

beforeEach(() => {
  vi.clearAllMocks();
  navigation.pathname = '/runs/run-1';
});

describe('useRunTab', () => {
  it('reads the tab from the URL and falls back to the landing tab', () => {
    expect(tabHook('tab=quality').current.activeTab).toBe('quality');
    expect(tabHook('tab=overview').current.activeTab).toBe('overview');
    expect(tabHook('tab=invented').current.activeTab).toBe('data');
    expect(tabHook().current.activeTab).toBe('data');
    expect(tabHook('', 'overview').current.activeTab).toBe('overview');
  });

  it('writes the chosen tab beside the rest of the query, without a history entry', () => {
    const result = tabHook('preset=process');

    act(() => result.current.selectTab('quality'));

    expect(navigation.replace).toHaveBeenCalledWith('/runs/run-1?preset=process&tab=quality');
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('leaves the landing tab unsaid and names every other tab', () => {
    const result = tabHook('tab=quality');

    act(() => result.current.selectTab('data'));
    expect(navigation.replace).toHaveBeenLastCalledWith('/runs/run-1');

    act(() => result.current.selectTab('overview'));
    expect(navigation.replace).toHaveBeenLastCalledWith('/runs/run-1?tab=overview');
  });

  it('keeps the tab the run opened on when the run later gains data', () => {
    navigation.search = '';
    const { result, rerender } = renderHook(
      ({ landingTab }: { landingTab: RunTab | null }) => useRunTab('run-1', landingTab),
      { initialProps: { landingTab: 'overview' as RunTab | null } }
    );

    rerender({ landingTab: 'data' });

    expect(result.current.activeTab).toBe('overview');
  });
});
