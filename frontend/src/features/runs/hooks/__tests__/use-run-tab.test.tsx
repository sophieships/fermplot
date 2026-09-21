import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useRunTab } from '../use-run-tab';

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  searchParams: new URLSearchParams(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mocks.replace, push: mocks.push }),
  usePathname: () => '/runs/run-1',
  useSearchParams: () => mocks.searchParams,
}));

function tabHook(query = '') {
  mocks.searchParams = new URLSearchParams(query);
  return renderHook(() => useRunTab('run-1')).result;
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.searchParams = new URLSearchParams();
});

describe('useRunTab', () => {
  it('reads the tab from the URL and falls back to the first one', () => {
    expect(tabHook('tab=quality').current.activeTab).toBe('quality');
    expect(tabHook('tab=invented').current.activeTab).toBe('overview');
    expect(tabHook().current.activeTab).toBe('overview');
  });

  it('writes the chosen tab beside the rest of the query, without a history entry', () => {
    const result = tabHook('preset=process');

    act(() => result.current.selectTab('quality'));

    expect(mocks.replace).toHaveBeenCalledWith('/runs/run-1?preset=process&tab=quality');
    expect(mocks.push).not.toHaveBeenCalled();
  });

  it('leaves the default tab unsaid, and the path bare when nothing else is in the query', () => {
    const result = tabHook('tab=quality');

    act(() => result.current.selectTab('overview'));

    expect(mocks.replace).toHaveBeenCalledWith('/runs/run-1');
  });
});
