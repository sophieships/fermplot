// @vitest-environment happy-dom

import '@/__tests__/setup.dom';
import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { createElement, type ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { createTestQueryClient } from '@/__tests__/query-client';
import { activityAPI } from '@/lib/api/endpoints/activity';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { runsAPI } from '@/lib/api/endpoints/runs';
import {
  useDashboardActivity,
  useDashboardExperiments,
  useNeedsAttention,
  utcDayKeys,
  windowStart,
} from '../use-dashboard-data';

vi.mock(
  '@/lib/api/endpoints/activity',
  () =>
    ({ activityAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/activity')
    >
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: vi.fn(), facets: vi.fn(), summary: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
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

function experiment(id: string, status: Experiment['status']): Experiment {
  return experimentFixture({ id, status });
}

describe('useDashboardExperiments', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('lists a planned experiment behind ten newer archived ones when none is active', async () => {
    const workspace = [
      ...Array.from({ length: 10 }, (_, index) => experiment(`archived-${index}`, 'archived')),
      experiment('planned-1', 'planned'),
    ];
    vi.mocked(experimentsAPI.list).mockImplementation(async (params) => {
      const matching = workspace.filter(
        (item) => !params?.status || params.status.includes(item.status)
      );
      return {
        experiments: matching.slice(0, params?.limit),
        total: matching.length,
        limit: params?.limit ?? 50,
        offset: 0,
      };
    });

    const { result } = renderHook(() => useDashboardExperiments(), {
      wrapper: withQueryClient(),
    });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(experimentsAPI.list).toHaveBeenCalledWith({ status: ['active'], limit: 5 });
    expect(experimentsAPI.list).toHaveBeenCalledWith({
      status: ['planned', 'completed'],
      limit: 5,
    });
    expect(result.current.experiments.map((item) => item.id)).toEqual(['planned-1']);
    expect(result.current.activeTotal).toBe(0);
  });

  it('puts active experiments first and stops at five', async () => {
    vi.mocked(experimentsAPI.list).mockImplementation(async (params) => {
      const ids = params?.status?.includes('active')
        ? ['a1', 'a2', 'a3']
        : ['p1', 'p2', 'p3', 'p4', 'p5'];
      return {
        experiments: ids.map((id) => experiment(id, id.startsWith('a') ? 'active' : 'planned')),
        total: ids.length,
        limit: 5,
        offset: 0,
      };
    });

    const { result } = renderHook(() => useDashboardExperiments(), {
      wrapper: withQueryClient(),
    });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.experiments.map((item) => item.id)).toEqual([
      'a1',
      'a2',
      'a3',
      'p1',
      'p2',
    ]);
  });

  it('lists an experiment once when it is in both snapshots', async () => {
    vi.mocked(experimentsAPI.list).mockImplementation(async (params) => {
      const ids = params?.status?.includes('active') ? ['p1'] : ['p1', 'p2', 'p3', 'p4', 'p5'];
      return {
        experiments: ids.map((id) => experiment(id, 'planned')),
        total: ids.length,
        limit: 5,
        offset: 0,
      };
    });

    const { result } = renderHook(() => useDashboardExperiments(), {
      wrapper: withQueryClient(),
    });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.experiments.map((item) => item.id)).toEqual([
      'p1',
      'p2',
      'p3',
      'p4',
      'p5',
    ]);
  });
});

describe('useNeedsAttention', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('asks for failed and dead-lettered jobs and flagged runs, and joins point counts', async () => {
    vi.mocked(ingestionsAPI.list).mockResolvedValue({
      jobs: [],
      total: 0,
      limit: 5,
      offset: 0,
      has_more: false,
    });
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [{ id: 'r1', name: 'Fed-batch A' }],
      total: 1,
      limit: 5,
      offset: 0,
    } as Awaited<ReturnType<typeof runsAPI.list>>);
    vi.mocked(runsAPI.summary).mockResolvedValue({
      sparkline_metric: null,
      columns: [],
      runs: [
        {
          sparkline: null,
          run_id: 'r1',
          quality: { good: 40, suspect: 2, bad: 0 },
          mappings_to_review: 0,
          sparkline_series_count: 0,
          sparkline_unavailable_reason: null,
          metrics: [],
        },
      ],
    });

    const { result } = renderHook(() => useNeedsAttention(), { wrapper: withQueryClient() });
    await waitFor(() => expect(result.current.flaggedRuns[0]?.quality).toBeTruthy());

    expect(ingestionsAPI.list).toHaveBeenCalledWith({
      status: ['failed', 'dead_letter'],
      limit: 5,
    });
    expect(runsAPI.list).toHaveBeenCalledWith({
      flagged: true,
      sort: 'created_at',
      order: 'desc',
      limit: 5,
    });
    expect(runsAPI.summary).toHaveBeenCalledWith({ ids: ['r1'] });
    expect(result.current.flaggedRuns).toEqual([
      { id: 'r1', name: 'Fed-batch A', quality: { good: 40, suspect: 2, bad: 0 } },
    ]);
    expect(result.current.flaggedTotal).toBe(1);
  });

  it('skips the point-count request when no run is flagged, also on retry', async () => {
    vi.mocked(ingestionsAPI.list).mockResolvedValue({
      jobs: [],
      total: 0,
      limit: 5,
      offset: 0,
      has_more: false,
    });
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [],
      total: 0,
      limit: 5,
      offset: 0,
    } as Awaited<ReturnType<typeof runsAPI.list>>);

    const { result } = renderHook(() => useNeedsAttention(), { wrapper: withQueryClient() });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    result.current.refetch();
    await waitFor(() => expect(ingestionsAPI.list).toHaveBeenCalledTimes(2));

    expect(runsAPI.summary).not.toHaveBeenCalled();
    expect(result.current.isError).toBe(false);
  });
});

describe('useDashboardActivity', () => {
  it('surfaces a failure instead of an empty list', async () => {
    vi.mocked(activityAPI.get).mockRejectedValue(new Error('Activity unreachable'));

    const { result } = renderHook(() => useDashboardActivity(), { wrapper: withQueryClient() });
    await waitFor(() => expect(result.current.isError).toBe(true));

    expect(result.current.events).toEqual([]);
  });
});
