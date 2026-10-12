import { createTestQueryClient } from '@/__tests__/query-client';
// @vitest-environment happy-dom
import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { createElement, type ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { activityAPI } from '@/lib/api/endpoints/activity';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { runsAPI } from '@/lib/api/endpoints/runs';
import {
  USAGE_WINDOW_DAYS,
  useDashboardUsage,
  utcDayKeys,
  windowStart,
} from '../use-dashboard-data';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/activity', () => ({ activityAPI: { get: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/activity')>);
vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>);
vi.mock('@/lib/api/endpoints/runs', () => ({ runsAPI: { list: vi.fn(), facets: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

function withQueryClient() {
  const client = createTestQueryClient();
  function QueryWrapper({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client }, children);
  }
  return QueryWrapper;
}

describe('utcDayKeys', () => {
  it('ends on the day of `now` and runs oldest first', () => {
    expect(utcDayKeys(new Date('2026-08-16T23:59:59Z'), 3)).toEqual([
      '2026-08-14',
      '2026-08-15',
      '2026-08-16',
    ]);
  });

  it('walks back across month and year boundaries', () => {
    expect(utcDayKeys(new Date('2026-03-02T00:00:00Z'), 3)).toEqual([
      '2026-02-28',
      '2026-03-01',
      '2026-03-02',
    ]);
    expect(utcDayKeys(new Date('2027-01-01T06:00:00Z'), 2)).toEqual(['2026-12-31', '2027-01-01']);
  });

  it('is unchanged by the time of day, so the query key survives a re-render', () => {
    expect(utcDayKeys(new Date('2026-08-16T00:00:01Z'), 5)).toEqual(
      utcDayKeys(new Date('2026-08-16T23:59:58Z'), 5)
    );
  });
});

describe('windowStart', () => {
  it('starts at midnight UTC on the oldest day of the window', () => {
    expect(windowStart(utcDayKeys(new Date('2026-08-16T18:00:00Z'), 7))).toBe(
      '2026-08-10T00:00:00Z'
    );
  });
});

describe('useDashboardUsage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('reads the whole window from the aggregate endpoint in one request', async () => {
    const days = [{ day: '2026-08-24', runs: 609, ingestions: 619 }];
    vi.mocked(activityAPI.get).mockResolvedValue({
      since: '2026-08-11T00:00:00Z',
      until: '2026-08-24T17:00:00Z',
      days,
    });

    const { result } = renderHook(() => useDashboardUsage(), { wrapper: withQueryClient() });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.buckets).toEqual(days);
    expect(activityAPI.get).toHaveBeenCalledTimes(1);
    expect(activityAPI.get).toHaveBeenCalledWith({
      since: windowStart(utcDayKeys(new Date(), USAGE_WINDOW_DAYS)),
    });
  });

  it('requests the aggregate endpoint once and nothing else', async () => {
    vi.mocked(activityAPI.get).mockResolvedValue({
      since: '2026-08-11T00:00:00Z',
      until: '2026-08-24T17:00:00Z',
      days: [],
    });

    const { result } = renderHook(() => useDashboardUsage(), { wrapper: withQueryClient() });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect({
      activity: vi.mocked(activityAPI.get).mock.calls.length,
      runs: vi.mocked(runsAPI.list).mock.calls.length,
      runFacets: vi.mocked(runsAPI.facets).mock.calls.length,
      ingestions: vi.mocked(ingestionsAPI.list).mock.calls.length,
    }).toEqual({ activity: 1, runs: 0, runFacets: 0, ingestions: 0 });
  });

  it('surfaces the failure instead of drawing a chart of zeros', async () => {
    vi.mocked(activityAPI.get).mockRejectedValue(new Error('Activity unreachable'));

    const { result } = renderHook(() => useDashboardUsage(), { wrapper: withQueryClient() });
    await waitFor(() => expect(result.current.isError).toBe(true));

    expect(result.current.buckets).toEqual([]);
  });
});
