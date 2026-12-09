import { act, renderHook, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runDetailFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { CompareAlignment } from '../lib/compare-alignment';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { compare: vi.fn(), get: vi.fn(), list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'workspace-1' }),
}));

vi.mock('@/lib/error-utils', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/error-utils')>()),
  logError: vi.fn(),
}));

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { type RunComparisonResponse, type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { CLOCK_ALIGNMENT_FALLBACK_NOTICE, useComparisonData } from '../hooks/use-comparison-data';
import {
  clockSpanFallbackNotice,
  shouldFallbackToRelativeAlignment,
} from '../lib/comparison-chart-options';

const RUN_A = 'run-a';
const RUN_B = 'run-b';

function response(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return comparisonResponseFixture({
    input_revisions: [{ run_id: RUN_A, data_revision: '0' }],
    request: comparisonRequestFixture({ run_ids: [RUN_A], max_points_per_series: 2000 }),
    ...overrides,
  });
}

function listRevisions(revisionOf: (runId: string) => string) {
  return async (params?: RunsListParams) => {
    const ids = params?.ids ?? [];
    return {
      runs: ids.map((id) => runListItemFixture({ id, data_revision: revisionOf(id) })),
      total: ids.length,
      limit: params?.limit ?? 50,
      offset: 0,
    };
  };
}

function unplottableClockResponse(): RunComparisonResponse {
  return response({
    alignment: { mode: 'absolute', x_field: 'timestamps', sparse: true, interpolation: 'none' },
    series: [
      {
        acquisition_id: FIXTURE_ACQUISITION_ID,
        descriptor: fixtureDescriptor(RUN_A, { unit_symbol: null }),
        series_id: 'ph',
        run_id: RUN_A,
        variable_name: 'ph',
        variable_display_name: 'Acidity',
        unit: null,
        observation_origins: [fixtureOrigin()],
        times: [0],
        source_time_hours: [0],
        timestamps: [null],
        values: [7],
        qualities: ['good'],
        summary: { last: 7, min: 7, max: 7, mean: 7, last_tie_count: 1 },
        original_point_count: 1,
        downsampled: false,
        frame: 'absolute',
        anchor_event_type: null,
        median_interval_hours: null,
        gap_after: [],
      },
    ],
  });
}

/** A clock response with one pH series per run, each point a UTC timestamp. */
function clockResponse(pointsByRun: Record<string, readonly string[]>): RunComparisonResponse {
  return response({
    alignment: { mode: 'absolute', x_field: 'timestamps', sparse: true, interpolation: 'none' },
    series: Object.entries(pointsByRun).map(([runId, stamps]) => ({
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(runId, { unit_symbol: null }),
      series_id: 'ph',
      run_id: runId,
      variable_name: 'ph',
      variable_display_name: 'Acidity',
      unit: null,
      observation_origins: stamps.map(() => fixtureOrigin()),
      times: stamps.map((_, index) => index),
      source_time_hours: stamps.map((_, index) => index),
      timestamps: [...stamps],
      values: stamps.map(() => 7),
      qualities: stamps.map(() => 'good'),
      summary: stamps.length ? { last: 7, min: 7, max: 7, mean: 7, last_tie_count: 1 } : null,
      original_point_count: stamps.length,
      downsampled: false,
      frame: 'absolute',
      anchor_event_type: null,
      median_interval_hours: null,
      gap_after: [],
    })),
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.get).mockImplementation(async (runId) =>
    runDetailFixture({ id: runId, data_revision: '0', catalog_fingerprint: 'a'.repeat(64) })
  );
  vi.mocked(runsAPI.list).mockImplementation(listRevisions(() => '0'));
  vi.mocked(runsAPI.compare).mockResolvedValue(response());
});

afterEach(() => {
  vi.useRealTimers();
});

describe('the first load', () => {
  it('fetches immediately, without waiting out the debounce', async () => {
    renderHook(() =>
      useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation' }, vi.fn())
    );

    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(1));
    expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({
      run_ids: [RUN_A],
      metrics: ['ph'],
      alignment: 'relative',
      event_anchor_kind: 'inoculation',
    });
  });

  it('asks for elapsed time with no anchor and keeps runs that have neither events nor clock time', async () => {
    const onFallback = vi.fn();
    vi.mocked(runsAPI.compare).mockResolvedValue(
      response({
        series: [RUN_A, RUN_B].map((runId) => ({
          acquisition_id: FIXTURE_ACQUISITION_ID,
          descriptor: fixtureDescriptor(runId, { unit_symbol: null }),
          series_id: 'ph',
          run_id: runId,
          variable_name: 'ph',
          variable_display_name: 'Acidity',
          unit: null,
          observation_origins: [fixtureOrigin(), fixtureOrigin()],
          times: [0, 24],
          source_time_hours: [0, 24],
          timestamps: [null, null],
          values: [7, 6],
          qualities: ['good', 'good'],
          summary: { last: 6, min: 6, max: 7, mean: 6.5, last_tie_count: 1 },
          original_point_count: 2,
          downsampled: false,
          frame: 'run_relative',
          anchor_event_type: null,
          median_interval_hours: 24,
          gap_after: [false, false],
        })),
      })
    );

    const { result } = renderHook(() =>
      useComparisonData(
        { runIds: [RUN_A, RUN_B], metrics: ['ph'], alignment: 'elapsed' },
        onFallback
      )
    );

    await waitFor(() => expect(result.current.comparison).not.toBeNull());
    const [request] = vi.mocked(runsAPI.compare).mock.calls[0];
    expect(request).toMatchObject({ alignment: 'relative' });
    expect(request.event_anchor_kind).toBeNull();
    expect(result.current.comparison?.series.map((series) => series.run_id)).toEqual([
      RUN_A,
      RUN_B,
    ]);
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('asks for nothing at all while the metric catalog is still settling', async () => {
    renderHook(() =>
      useComparisonData(
        { runIds: [RUN_A], metrics: [], alignment: 'inoculation', enabled: false },
        vi.fn()
      )
    );

    await act(async () => undefined);
    expect(runsAPI.compare).not.toHaveBeenCalled();
  });

  it('asks for nothing when the cohort is empty', async () => {
    renderHook(() => useComparisonData({ runIds: [], metrics: [], alignment: 'clock' }, vi.fn()));

    await act(async () => undefined);
    expect(runsAPI.compare).not.toHaveBeenCalled();
  });
});

describe('changing the selection', () => {
  it('debounces a change by 300 ms, and sends only the last one', async () => {
    vi.useFakeTimers();
    const { rerender } = renderHook(
      (runIds: string[]) =>
        useComparisonData({ runIds, metrics: ['ph'], alignment: 'inoculation' }, vi.fn()),
      { initialProps: [RUN_A] }
    );

    await act(async () => undefined);
    expect(runsAPI.compare).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(5000);
    });

    rerender([RUN_A, RUN_B]);
    rerender([RUN_A, RUN_B, 'run-c']);
    await act(async () => {
      vi.advanceTimersByTime(299);
    });
    expect(runsAPI.compare).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(runsAPI.compare).toHaveBeenCalledTimes(2);
    expect(vi.mocked(runsAPI.compare).mock.calls[1][0]).toMatchObject({
      run_ids: [RUN_A, RUN_B, 'run-c'],
    });
  });

  it('holds edits made within a second of a chart update until they stop', async () => {
    vi.useFakeTimers();
    const { rerender } = renderHook(
      (runIds: string[]) =>
        useComparisonData({ runIds, metrics: ['ph'], alignment: 'inoculation' }, vi.fn()),
      { initialProps: [RUN_A, RUN_B, 'run-c', 'run-d'] }
    );
    await act(async () => undefined);
    expect(runsAPI.compare).toHaveBeenCalledTimes(1);

    const editAt = async (elapsedMs: number, runIds: string[]) => {
      await act(async () => {
        vi.advanceTimersByTime(elapsedMs);
      });
      rerender(runIds);
    };
    await editAt(400, [RUN_A, RUN_B, 'run-c']);
    await editAt(300, [RUN_A, RUN_B]);
    await editAt(200, [RUN_A]);
    await act(async () => {
      vi.advanceTimersByTime(299);
    });
    expect(runsAPI.compare).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(runsAPI.compare).toHaveBeenCalledTimes(2);
    expect(vi.mocked(runsAPI.compare).mock.calls[1][0]).toMatchObject({ run_ids: [RUN_A] });
  });

  it('aborts the request in flight when the cohort changes', async () => {
    const signals: (AbortSignal | null | undefined)[] = [];
    vi.mocked(runsAPI.compare).mockImplementation((_body, options) => {
      signals.push(options?.signal);
      // The first request never settles; otherwise it resolves before the rerender and nothing is left to abort.
      return signals.length === 1 ? new Promise(() => undefined) : Promise.resolve(response());
    });

    const { rerender } = renderHook(
      (runIds: string[]) =>
        useComparisonData({ runIds, metrics: ['ph'], alignment: 'inoculation' }, vi.fn()),
      { initialProps: [RUN_A] }
    );
    await waitFor(() => expect(signals).toHaveLength(1));

    rerender([RUN_A, RUN_B]);
    await waitFor(() => expect(signals).toHaveLength(2));

    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);
  });

  it('reloads at once when asked, skipping the debounce', async () => {
    const { result } = renderHook(() =>
      useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation' }, vi.fn())
    );
    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(1));

    await act(async () => result.current.reload());

    expect(runsAPI.compare).toHaveBeenCalledTimes(2);
  });
});

describe('the clock-time fallback', () => {
  it('retries on elapsed hours, says so, and hands the alignment back to the URL', async () => {
    const onFallback = vi.fn();
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce(unplottableClockResponse())
      .mockResolvedValueOnce(response());

    const { result } = renderHook(() =>
      useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'clock' }, onFallback)
    );

    await waitFor(() =>
      expect(result.current.fallbackNotice).toBe(CLOCK_ALIGNMENT_FALLBACK_NOTICE)
    );
    expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({ alignment: 'absolute' });
    expect(vi.mocked(runsAPI.compare).mock.calls[1][0]).toMatchObject({
      alignment: 'relative',
      event_anchor_kind: 'inoculation',
    });
    expect(onFallback).toHaveBeenCalledWith('inoculation');
  });

  it('retries on elapsed hours when the runs sit weeks apart, naming the span', async () => {
    const onFallback = vi.fn();
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce(
        clockResponse({
          [RUN_A]: ['2026-01-10T00:00:00Z', '2026-01-12T00:00:00Z'],
          [RUN_B]: ['2026-01-28T00:00:00Z', '2026-01-30T00:00:00Z'],
        })
      )
      .mockResolvedValueOnce(response());

    const { result } = renderHook(() =>
      useComparisonData({ runIds: [RUN_A, RUN_B], metrics: ['ph'], alignment: 'clock' }, onFallback)
    );

    await waitFor(() =>
      expect(result.current.fallbackNotice).toBe(
        'Clock time would spread these runs over 20 days, more than 3 times the longest run (48 h), ' +
          'so this view shows elapsed hours from inoculation.'
      )
    );
    expect(vi.mocked(runsAPI.compare).mock.calls[1][0]).toMatchObject({
      alignment: 'relative',
      event_anchor_kind: 'inoculation',
    });
    expect(onFallback).toHaveBeenCalledWith('inoculation');
  });

  it('keeps the notice through the reload its own alignment change starts', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce(
        clockResponse({
          [RUN_A]: ['2026-01-10T00:00:00Z', '2026-01-12T00:00:00Z'],
          [RUN_B]: ['2026-01-28T00:00:00Z', '2026-01-30T00:00:00Z'],
        })
      )
      .mockResolvedValue(response());

    const { result } = renderHook(() => {
      const [alignment, setAlignment] = useState<CompareAlignment>('clock');
      return {
        alignment,
        data: useComparisonData(
          { runIds: [RUN_A, RUN_B], metrics: ['ph'], alignment },
          setAlignment
        ),
      };
    });

    await waitFor(() => expect(result.current.alignment).toBe('inoculation'));
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(result.current.data.loading).toBe(false));
    expect(result.current.alignment).toBe('inoculation');
    expect(result.current.data.fallbackNotice).toBe(
      'Clock time would spread these runs over 20 days, more than 3 times the longest run (48 h), ' +
        'so this view shows elapsed hours from inoculation.'
    );
  });

  it('clears the notice when other runs are loaded before the fallback reload', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce(
        clockResponse({
          [RUN_A]: ['2026-01-10T00:00:00Z', '2026-01-12T00:00:00Z'],
          [RUN_B]: ['2026-01-28T00:00:00Z', '2026-01-30T00:00:00Z'],
        })
      )
      .mockResolvedValue(response());

    const { result, rerender } = renderHook(
      ({ runIds, alignment }: { runIds: string[]; alignment: CompareAlignment }) =>
        useComparisonData({ runIds, metrics: ['ph'], alignment }, vi.fn()),
      { initialProps: { runIds: [RUN_A, RUN_B], alignment: 'clock' } }
    );
    await waitFor(() => expect(result.current.fallbackNotice).not.toBeNull());

    rerender({ runIds: [RUN_A], alignment: 'clock' });
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.fallbackNotice).toBeNull();
  });

  it('leaves a clock response that plots alone', async () => {
    const onFallback = vi.fn();
    vi.mocked(runsAPI.compare).mockResolvedValue(
      response({
        alignment: { mode: 'absolute', x_field: 'timestamps', sparse: true, interpolation: 'none' },
        series: [
          {
            acquisition_id: FIXTURE_ACQUISITION_ID,
            descriptor: fixtureDescriptor(RUN_A, { unit_symbol: null }),
            series_id: 'ph',
            run_id: RUN_A,
            variable_name: 'ph',
            variable_display_name: 'Acidity',
            unit: null,
            observation_origins: [fixtureOrigin()],
            times: [0],
            source_time_hours: [0],
            timestamps: ['2026-08-18T00:00:00Z'],
            values: [7],
            qualities: ['good'],
            summary: { last: 7, min: 7, max: 7, mean: 7, last_tie_count: 1 },
            original_point_count: 1,
            downsampled: false,
            frame: 'absolute',
            anchor_event_type: null,
            median_interval_hours: null,
            gap_after: [],
          },
        ],
      })
    );

    const { result } = renderHook(() =>
      useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'clock' }, onFallback)
    );

    await waitFor(() => expect(result.current.comparison).not.toBeNull());
    expect(runsAPI.compare).toHaveBeenCalledTimes(1);
    expect(result.current.fallbackNotice).toBeNull();
    expect(onFallback).not.toHaveBeenCalled();
  });
});

describe('clockSpanFallbackNotice', () => {
  it('keeps clock time when the cohort spans exactly three times its longest run', () => {
    expect(
      clockSpanFallbackNotice(
        clockResponse({
          [RUN_A]: ['2026-01-10T00:00:00Z', '2026-01-11T00:00:00Z'],
          [RUN_B]: ['2026-01-12T12:00:00Z', '2026-01-13T00:00:00Z'],
        })
      )
    ).toBeNull();
  });

  it('names the span in hours when it is under three days', () => {
    expect(
      clockSpanFallbackNotice(
        clockResponse({
          [RUN_A]: ['2026-01-10T00:00:00Z', '2026-01-10T10:00:00Z'],
          [RUN_B]: ['2026-01-11T20:00:00Z', '2026-01-11T22:00:00Z'],
        })
      )
    ).toBe(
      'Clock time would spread these runs over 46 h, more than 3 times the longest run (10 h), ' +
        'so this view shows elapsed hours from inoculation.'
    );
  });

  it('measures a run by its stored duration, not by the requested metric’s points', () => {
    // Two 48 h runs; their assay points are an hour apart and one point each.
    const runs = [RUN_A, RUN_B].map((id) => runListItemFixture({ id, duration_hours: 48 }));
    expect(
      clockSpanFallbackNotice({
        ...clockResponse({
          [RUN_A]: ['2026-01-10T10:00:00Z'],
          [RUN_B]: ['2026-01-10T11:00:00Z'],
        }),
        runs,
      })
    ).toBeNull();
  });

  it('ignores points without a timestamp and a single run', () => {
    expect(
      clockSpanFallbackNotice(
        clockResponse({ [RUN_A]: ['2026-01-10T00:00:00Z', '2026-03-10T00:00:00Z'] })
      )
    ).toBeNull();
  });

  it('is null for an elapsed-hours response', () => {
    expect(clockSpanFallbackNotice(response())).toBeNull();
  });
});

describe('shouldFallbackToRelativeAlignment', () => {
  it('is true only for an absolute response that has hours but no timestamps', () => {
    expect(shouldFallbackToRelativeAlignment(unplottableClockResponse())).toBe(true);
  });

  it('is false for a relative response, however empty', () => {
    expect(shouldFallbackToRelativeAlignment(response())).toBe(false);
  });

  it('is false when there is nothing to re-ask for either', () => {
    expect(
      shouldFallbackToRelativeAlignment(
        response({
          alignment: {
            mode: 'absolute',
            x_field: 'timestamps',
            sparse: true,
            interpolation: 'none',
          },
          series: [],
        })
      )
    ).toBe(false);
  });
});

class RevisionChannel {
  static current: RevisionChannel;
  onmessage: ((event: MessageEvent) => void) | null = null;
  constructor() {
    RevisionChannel.current = this;
  }
  close() {}
}

function revisionResponse(revision: string) {
  return response({
    fingerprint: revision.repeat(64),
    input_revisions: [{ run_id: RUN_A, data_revision: revision }],
  });
}

it('reloads on a cross-tab revision and ignores an older in-flight cohort', async () => {
  vi.stubGlobal('BroadcastChannel', RevisionChannel);
  let latestRevision = '0';
  vi.mocked(runsAPI.list).mockImplementation(listRevisions(() => latestRevision));
  const pending = new Map<string, (value: RunComparisonResponse) => void>();
  vi.mocked(runsAPI.compare).mockImplementation((request) => {
    const revision = request.expected_revisions?.[0].expected_data_revision ?? '0';
    return revision === '0'
      ? Promise.resolve(revisionResponse('0'))
      : new Promise((resolve) => pending.set(revision, resolve));
  });
  const { result } = renderHook(() =>
    useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation' }, vi.fn())
  );
  await waitFor(() =>
    expect(result.current.comparison?.input_revisions[0].data_revision).toBe('0')
  );
  const advance = async (revision: string) => {
    latestRevision = revision;
    await act(async () =>
      RevisionChannel.current.onmessage?.(
        new MessageEvent('message', {
          data: { scopeKey: 'workspace-1', runId: RUN_A, dataRevision: revision },
        })
      )
    );
  };
  await advance('1');
  expect(result.current.error).toBeNull();
  expect(result.current.comparison?.input_revisions[0].data_revision).toBe('0');
  await advance('2');
  await act(async () => pending.get('2')?.(revisionResponse('2')));
  await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('2'.repeat(64)));
  await act(async () => pending.get('1')?.(revisionResponse('1')));
  expect(result.current.comparison?.input_revisions[0].data_revision).toBe('2');
  expect(result.current.error).toBeNull();
  vi.unstubAllGlobals();
});

it('discovers and pins fresh inputs on focus and reconnect, and says nothing', async () => {
  const { result } = renderHook(() =>
    useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation' }, vi.fn())
  );
  await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(1));
  await act(async () => window.dispatchEvent(new Event('focus')));
  await act(async () => window.dispatchEvent(new Event('online')));
  expect(runsAPI.list).toHaveBeenCalledTimes(3);
  expect(runsAPI.compare).toHaveBeenCalledTimes(3);
  expect(vi.mocked(runsAPI.compare).mock.lastCall?.[0]).toMatchObject({
    expected_revisions: [{ run_id: RUN_A, expected_data_revision: '0' }],
    expected_catalog_fingerprint: 'a'.repeat(64),
  });
  expect(result.current.error).toBeNull();
  expect(result.current.comparison).not.toBeNull();
});

it('reads every revision in one list call and the catalog from one run', async () => {
  vi.mocked(runsAPI.list).mockImplementation(listRevisions((id) => (id === RUN_A ? '3' : '5')));
  renderHook(() =>
    useComparisonData(
      { runIds: [RUN_A, RUN_B], metrics: ['ph'], alignment: 'inoculation' },
      vi.fn()
    )
  );

  await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(1));
  expect(runsAPI.list).toHaveBeenCalledTimes(1);
  const [listParams] = vi.mocked(runsAPI.list).mock.calls[0];
  expect(listParams).toMatchObject({ ids: [RUN_A, RUN_B], limit: 2 });
  expect(listParams?.status).toContain('archived');
  expect(runsAPI.get).toHaveBeenCalledTimes(1);
  expect(vi.mocked(runsAPI.get).mock.calls[0][0]).toBe(RUN_A);
  expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({
    expected_revisions: [
      { run_id: RUN_A, expected_data_revision: '3' },
      { run_id: RUN_B, expected_data_revision: '5' },
    ],
    expected_catalog_fingerprint: 'a'.repeat(64),
  });
});

it('says a selected run is gone instead of comparing without it', async () => {
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: [runListItemFixture({ id: RUN_A, data_revision: '0' })],
    total: 1,
    limit: 2,
    offset: 0,
  });
  const { result } = renderHook(() =>
    useComparisonData(
      { runIds: [RUN_A, RUN_B], metrics: ['ph'], alignment: 'inoculation' },
      vi.fn()
    )
  );

  await waitFor(() =>
    expect(result.current.error).toBe('One of the selected runs is no longer available.')
  );
  expect(runsAPI.compare).not.toHaveBeenCalled();
});

it('rediscovers both identities and replots after a comparison revision conflict', async () => {
  let listedRevision = '0';
  vi.mocked(runsAPI.list).mockImplementation(listRevisions(() => listedRevision));
  vi.mocked(runsAPI.get)
    .mockResolvedValueOnce(runDetailFixture({ id: RUN_A, catalog_fingerprint: 'a'.repeat(64) }))
    .mockResolvedValueOnce(runDetailFixture({ id: RUN_A, catalog_fingerprint: 'c'.repeat(64) }));
  vi.mocked(runsAPI.compare)
    .mockImplementationOnce(async () => {
      listedRevision = '1';
      throw new APIError(409, 'Conflict', { detail: { code: 'comparison_revision_mismatch' } });
    })
    .mockResolvedValueOnce(revisionResponse('1'));
  const { result } = renderHook(() =>
    useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation' }, vi.fn())
  );
  await waitFor(() =>
    expect(result.current.comparison?.input_revisions[0].data_revision).toBe('1')
  );
  expect(vi.mocked(runsAPI.compare).mock.lastCall?.[0]).toMatchObject({
    expected_revisions: [{ run_id: RUN_A, expected_data_revision: '1' }],
    expected_catalog_fingerprint: 'c'.repeat(64),
  });
  expect(runsAPI.list).toHaveBeenCalledTimes(2);
  expect(runsAPI.get).toHaveBeenCalledTimes(2);
  expect(result.current.error).toBeNull();
});

it('reports an expired shared snapshot before an explicit refresh loads current inputs', async () => {
  vi.mocked(runsAPI.compare).mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'comparison_revision_mismatch' } })
  );
  const snapshot = {
    series_representation: 'acquisition-v1' as const,
    input_revisions: [{ run_id: RUN_A, data_revision: '0' }],
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
  };
  const { result } = renderHook(() =>
    useComparisonData(
      { runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation', snapshot },
      vi.fn()
    )
  );
  await waitFor(() => expect(result.current.error).toContain('shared comparison is out of date'));
  expect(runsAPI.get).not.toHaveBeenCalled();
  expect(result.current.comparison).toBeNull();
  await act(async () => result.current.reload());
  await waitFor(() => expect(result.current.comparison).not.toBeNull());
  expect(runsAPI.get).toHaveBeenCalledTimes(1);
});

it('checks the current response fingerprint when opening a v1 link', async () => {
  vi.mocked(runsAPI.compare).mockResolvedValueOnce(
    response({ series_representation: 'acquisition-v2', fingerprint: 'c'.repeat(64) })
  );
  const snapshot = {
    series_representation: 'acquisition-v1' as const,
    input_revisions: [{ run_id: RUN_A, data_revision: '0' }],
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
  };
  const { result } = renderHook(() =>
    useComparisonData(
      { runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation', snapshot },
      vi.fn()
    )
  );
  await waitFor(() =>
    expect(result.current.error).toBe(
      'This shared comparison no longer matches its saved parameters. Refresh to load the current comparison.'
    )
  );
  expect(runsAPI.compare).toHaveBeenCalledTimes(1);
});
