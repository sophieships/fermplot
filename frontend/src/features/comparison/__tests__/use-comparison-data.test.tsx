import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { compare: vi.fn() },
}));

vi.mock('@/lib/error-utils', () => ({ logError: vi.fn() }));

import { runsAPI } from '@/lib/api/endpoints/runs';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import { CLOCK_ALIGNMENT_FALLBACK_NOTICE, useComparisonData } from '../hooks/use-comparison-data';
import { shouldFallbackToRelativeAlignment } from '../lib/comparison-chart-options';

/**
 * The one genuinely stateful thing on Compare: an abort per selection change, a debounce,
 * and a silent retry on a different alignment.
 *
 * Each of these is a rule that is invisible in what the screen draws — a second request
 * that should not have been sent, or a first response that should not have been shown —
 * so none of them can be checked by looking at the panels.
 */
const RUN_A = 'run-a';
const RUN_B = 'run-b';

function response(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return {
    request: { run_ids: [RUN_A], alignment: 'relative', max_points_per_series: 2000 },
    alignment: { mode: 'relative', x_field: 'time_hours', sparse: true, interpolation: 'none' },
    runs: [],
    metrics: [],
    series: [],
    missing_series: [],
    warnings: [],
    ...overrides,
  } as RunComparisonResponse;
}

/** An absolute response whose points carry elapsed hours and no timestamp at all. */
function unplottableClockResponse(): RunComparisonResponse {
  return response({
    alignment: { mode: 'absolute', x_field: 'ts_utc', sparse: true, interpolation: 'none' },
    series: [
      {
        run_id: RUN_A,
        variable_name: 'ph',
        variable_display_name: 'Acidity',
        unit: null,
        points: [{ time_hours: 0, ts_utc: null, value: 7, quality: 'good' }],
        point_count: 1,
        original_point_count: 1,
        downsampled: false,
      },
    ] as RunComparisonResponse['series'],
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.compare).mockResolvedValue(response() as never);
});

afterEach(() => {
  vi.useRealTimers();
});

describe('the first load', () => {
  // A mount from a complete deep-link URL has nothing to debounce: the reader followed a
  // link and is waiting on it.
  it('fetches immediately, without waiting out the debounce', async () => {
    renderHook(() =>
      useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'inoculation' }, vi.fn())
    );

    await waitFor(() => expect(runsAPI.compare).toHaveBeenCalledTimes(1));
    expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({
      run_ids: [RUN_A],
      metrics: ['ph'],
      alignment: 'relative',
      event_anchor: 'inoculation',
    });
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
  // Rapid add/remove walks through intermediate cohorts, and each one used to fire its own
  // compare POST that the API can shed under load (#549).
  it('debounces a change by 300 ms, and sends only the last one', async () => {
    vi.useFakeTimers();
    const { rerender } = renderHook(
      (runIds: string[]) =>
        useComparisonData({ runIds, metrics: ['ph'], alignment: 'inoculation' }, vi.fn()),
      { initialProps: [RUN_A] }
    );

    await act(async () => undefined);
    expect(runsAPI.compare).toHaveBeenCalledTimes(1);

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

  // The response of a cohort the reader has already moved on from is not an answer to the
  // question on screen; it is aborted rather than rendered and then replaced.
  it('aborts the request in flight when the cohort changes', async () => {
    const signals: (AbortSignal | undefined)[] = [];
    vi.mocked(runsAPI.compare).mockImplementation(((
      _body: unknown,
      options?: { signal?: AbortSignal }
    ) => {
      signals.push(options?.signal);
      // The first request never settles, which is what "in flight" means. Without this
      // it resolves before the rerender and there is nothing left to abort.
      return signals.length === 1 ? new Promise(() => undefined) : Promise.resolve(response());
    }) as never);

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
      .mockResolvedValueOnce(unplottableClockResponse() as never)
      .mockResolvedValueOnce(response() as never);

    const { result } = renderHook(() =>
      useComparisonData({ runIds: [RUN_A], metrics: ['ph'], alignment: 'clock' }, onFallback)
    );

    await waitFor(() =>
      expect(result.current.fallbackNotice).toBe(CLOCK_ALIGNMENT_FALLBACK_NOTICE)
    );
    // The retry is silent; the fallback is not.
    expect(vi.mocked(runsAPI.compare).mock.calls[0][0]).toMatchObject({ alignment: 'absolute' });
    expect(vi.mocked(runsAPI.compare).mock.calls[1][0]).toMatchObject({
      alignment: 'relative',
      event_anchor: 'inoculation',
    });
    // Only the caller owns the URL, so the hook reports rather than writes.
    expect(onFallback).toHaveBeenCalledWith('inoculation');
  });

  it('leaves a clock response that plots alone', async () => {
    const onFallback = vi.fn();
    vi.mocked(runsAPI.compare).mockResolvedValue(
      response({
        alignment: { mode: 'absolute', x_field: 'ts_utc', sparse: true, interpolation: 'none' },
        series: [
          {
            run_id: RUN_A,
            variable_name: 'ph',
            variable_display_name: 'Acidity',
            unit: null,
            points: [{ time_hours: 0, ts_utc: '2026-08-18T00:00:00Z', value: 7, quality: 'good' }],
            point_count: 1,
            original_point_count: 1,
            downsampled: false,
          },
        ] as RunComparisonResponse['series'],
      }) as never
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

describe('shouldFallbackToRelativeAlignment', () => {
  // The distinction is the whole point: a comparison with no numbers at all is a run
  // problem the empty state explains, while one whose points all carry `time_hours` and no
  // `ts_utc` is a question asked on the wrong axis, which the view can answer by asking again.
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
          alignment: { mode: 'absolute', x_field: 'ts_utc', sparse: true, interpolation: 'none' },
          series: [],
        })
      )
    ).toBe(false);
  });
});
