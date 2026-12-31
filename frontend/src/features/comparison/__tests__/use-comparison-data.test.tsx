import { act, renderHook, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredBody,
  deferredReply,
  inTurn,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runDetailFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import { TestAuthProvider } from '@/__tests__/test-app';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import {
  CLOCK_ALIGNMENT_FALLBACK_NOTICE,
  type ComparisonRequestParams,
  useComparisonData,
  usePinnedSnapshot,
} from '../hooks/use-comparison-data';
import type { CompareAlignment } from '../lib/compare-alignment';
import {
  clockSpanFallbackNotice,
  shouldFallbackToRelativeAlignment,
} from '../lib/comparison-chart-options';
import { parseComparisonSnapshot } from '../lib/comparison-provenance';

const RUN_A = 'aaaaaaaa-1111-4222-8333-444444444444';
const RUN_B = 'bbbbbbbb-1111-4222-8333-444444444444';
const RUN_C = 'cccccccc-1111-4222-8333-444444444444';
const RUN_D = 'dddddddd-1111-4222-8333-444444444444';
const COMPARE = '/api/runs/compare';
const CATALOG = 'a'.repeat(64);
const CLOCK = {
  mode: 'absolute',
  x_field: 'timestamps',
  sparse: true,
  interpolation: 'none',
} as const;
const SPAN_NOTICE =
  'Clock time would spread these runs over 20 days, more than 3 times the longest run (48 h), ' +
  'so this view shows elapsed hours from inoculation.';

function response(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return comparisonResponseFixture({
    input_revisions: [{ run_id: RUN_A, data_revision: '0' }],
    request: comparisonRequestFixture({ run_ids: [RUN_A], max_points_per_series: 2000 }),
    ...overrides,
  });
}

function phSeries(
  runId: string,
  timestamps: readonly (string | null)[],
  overrides: Partial<RunComparisonSeries> = {}
): RunComparisonSeries {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(runId, { unit_symbol: null }),
    series_id: 'ph',
    run_id: runId,
    variable_name: 'ph',
    variable_display_name: 'Acidity',
    unit: null,
    observation_origins: timestamps.map(() => fixtureOrigin()),
    times: timestamps.map((_, index) => index),
    source_time_hours: timestamps.map((_, index) => index),
    timestamps: [...timestamps],
    values: timestamps.map(() => 7),
    qualities: timestamps.map(() => 'good'),
    summary: { last: 7, min: 7, max: 7, mean: 7, last_tie_count: 1 },
    original_point_count: timestamps.length,
    downsampled: false,
    frame: 'absolute',
    anchor_event_type: null,
    median_interval_hours: null,
    gap_after: timestamps.map(() => false),
    ...overrides,
  };
}

/** A clock response with one pH series per run, each point a UTC timestamp. */
function clockResponse(
  pointsByRun: Record<string, readonly (string | null)[]>
): RunComparisonResponse {
  return response({
    alignment: CLOCK,
    series: Object.entries(pointsByRun).map(([runId, stamps]) => phSeries(runId, stamps)),
  });
}

const unplottableClockResponse = () => clockResponse({ [RUN_A]: [null] });
const weeksApartResponse = () =>
  clockResponse({
    [RUN_A]: ['2026-01-10T00:00:00Z', '2026-01-12T00:00:00Z'],
    [RUN_B]: ['2026-01-28T00:00:00Z', '2026-01-30T00:00:00Z'],
  });

function revisionResponse(revision: string) {
  return response({
    fingerprint: revision.repeat(64),
    input_revisions: [{ run_id: RUN_A, data_revision: revision }],
  });
}

class RevisionChannel {
  static current: RevisionChannel;
  onmessage: ((event: MessageEvent) => void) | null = null;
  constructor() {
    RevisionChannel.current = this;
  }
  close() {}
}

function broadcastRevision(dataRevision: string) {
  RevisionChannel.current.onmessage?.(
    new MessageEvent('message', {
      data: { scopeKey: 'person:workspace', runId: RUN_A, dataRevision },
    })
  );
}

let api: ApiFetchStub;
const compared = () => api.requestsTo('post', COMPARE).map((request) => request.body);

function serveRevisions(revisionOf: (runId: string) => string) {
  api.on('get', '/api/runs', ({ query }) => {
    const runs = query
      .getAll('ids')
      .map((id) => runListItemFixture({ id, data_revision: revisionOf(id) }));
    return { runs, total: runs.length, limit: Number(query.get('limit')), offset: 0 };
  });
}

async function deliverLate(
  late: ReturnType<typeof deferredBody<RunComparisonResponse>>,
  body: RunComparisonResponse
) {
  await act(async () => {
    late.resolve(body);
    // The body crosses the stream and the client's decoding before the hook sees it.
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

function compare(
  params: Partial<ComparisonRequestParams> = {},
  onFallback: (alignment: CompareAlignment) => void = () => undefined
) {
  return renderHook(
    (changed: Partial<ComparisonRequestParams>) => {
      const request: ComparisonRequestParams = {
        runIds: [RUN_A],
        metrics: ['ph'],
        alignment: 'inoculation',
        ...params,
        ...changed,
      };
      return useComparisonData(request, usePinnedSnapshot(request.snapshot), onFallback);
    },
    { initialProps: {}, wrapper: TestAuthProvider }
  );
}

/** Moves the clock, then lets the requests that came due settle. */
const advance = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
    await vi.advanceTimersByTimeAsync(0);
  });

beforeEach(() => {
  vi.stubGlobal('BroadcastChannel', RevisionChannel);
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubApiFetch();
  serveRevisions(() => '0');
  api.on('get', '/api/runs/{run_id}', ({ pathParams }) =>
    runDetailFixture({ id: pathParams.run_id, data_revision: '0', catalog_fingerprint: CATALOG })
  );
  api.on('post', COMPARE, response());
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('the first load', () => {
  it.each([true, false])(
    'fetches once as soon as the initial metrics are ready (enabled=%s)',
    async (enabled) => {
      vi.useFakeTimers();
      const { result, rerender } = compare({ enabled });
      if (!enabled) rerender({ enabled: true });
      await advance(0);

      expect(result.current.comparison).not.toBeNull();
      expect(compared()).toMatchObject([
        {
          run_ids: [RUN_A],
          metrics: ['ph'],
          alignment: 'relative',
          event_anchor_kind: 'inoculation',
        },
      ]);
    }
  );

  it('asks for elapsed time with no anchor and keeps runs that have neither events nor clock time', async () => {
    const onFallback = vi.fn();
    api.on(
      'post',
      COMPARE,
      response({
        series: [RUN_A, RUN_B].map((runId) =>
          phSeries(runId, [null, null], { times: [0, 24], frame: 'run_relative' })
        ),
      })
    );
    const { result } = compare({ runIds: [RUN_A, RUN_B], alignment: 'elapsed' }, onFallback);

    await waitFor(() => expect(result.current.comparison).not.toBeNull());
    expect(compared()).toMatchObject([{ alignment: 'relative', event_anchor_kind: null }]);
    expect(result.current.comparison?.series.map((series) => series.run_id)).toEqual([
      RUN_A,
      RUN_B,
    ]);
    expect(onFallback).not.toHaveBeenCalled();
  });

  it.each([
    ['the metric catalog is still settling', { metrics: [], enabled: false }],
    ['the cohort is empty', { runIds: [], metrics: [], alignment: 'clock' as const }],
  ])('asks for nothing while %s', async (_, params) => {
    vi.useFakeTimers();
    const { result } = compare(params);

    await advance(5000);
    expect(api.requests).toEqual([]);
    expect(result.current.loading).toBe(false);
  });
});

describe('changing the selection', () => {
  it('debounces a change by 300 ms, and sends only the last one', async () => {
    vi.useFakeTimers();
    const { rerender } = compare();
    await advance(0);
    await advance(5000);

    rerender({ runIds: [RUN_A, RUN_B] });
    rerender({ runIds: [RUN_A, RUN_B, RUN_C] });
    await advance(299);
    expect(compared()).toHaveLength(1);

    await advance(1);
    expect(compared().slice(1)).toMatchObject([{ run_ids: [RUN_A, RUN_B, RUN_C] }]);
  });

  it('holds edits made within a second of a chart update until they stop', async () => {
    vi.useFakeTimers();
    const { rerender } = compare({ runIds: [RUN_A, RUN_B, RUN_C, RUN_D] });
    await advance(0);

    await advance(400);
    rerender({ runIds: [RUN_A, RUN_B, RUN_C] });
    await advance(300);
    rerender({ runIds: [RUN_A, RUN_B] });
    await advance(200);
    rerender({ runIds: [RUN_A] });
    await advance(299);
    expect(compared()).toHaveLength(1);

    await advance(1);
    expect(compared().slice(1)).toMatchObject([{ run_ids: [RUN_A] }]);
  });

  it('aborts the request in flight when the cohort changes', async () => {
    api.on('post', COMPARE, inTurn(deferredReply<RunComparisonResponse>().promise, response()));
    const { result, rerender } = compare();
    await waitFor(() => expect(compared()).toHaveLength(1));

    rerender({ runIds: [RUN_A, RUN_B] });
    await waitFor(() => expect(result.current.comparison).not.toBeNull());

    expect(api.requestsTo('post', COMPARE).map((request) => request.signal?.aborted)).toEqual([
      true,
      false,
    ]);
    expect(result.current.error).toBeNull();
  });

  // Both answers read the same revisions, so only the order of the requests tells them apart.
  it('ignores a success that arrives late for the previous cohort', async () => {
    const older = deferredBody<RunComparisonResponse>();
    api.on('post', COMPARE, inTurn(older.response, response({ fingerprint: 'c'.repeat(64) })));
    const { result, rerender } = compare();
    await waitFor(() => expect(compared()).toHaveLength(1));

    rerender({ runIds: [RUN_A, RUN_B] });
    await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('c'.repeat(64)));
    await deliverLate(older, response({ fingerprint: 'd'.repeat(64) }));

    expect(result.current.comparison?.fingerprint).toBe('c'.repeat(64));
    expect(result.current.error).toBeNull();
  });

  it('reloads at once when asked, skipping the debounce', async () => {
    vi.useFakeTimers();
    const { result } = compare();
    await advance(0);

    act(() => result.current.reload());
    await advance(0);

    expect(compared()).toHaveLength(2);
  });
});

describe('the clock-time fallback', () => {
  it.each([
    ['the response has no timestamps', unplottableClockResponse(), CLOCK_ALIGNMENT_FALLBACK_NOTICE],
    ['the runs sit weeks apart, naming the span', weeksApartResponse(), SPAN_NOTICE],
  ])(
    'retries on elapsed hours and hands the alignment back to the URL when %s',
    async (_, first, notice) => {
      const onFallback = vi.fn();
      api.on('post', COMPARE, inTurn(first, response()));
      const { result } = compare({ runIds: [RUN_A, RUN_B], alignment: 'clock' }, onFallback);

      await waitFor(() => expect(result.current.fallbackNotice).toBe(notice));
      expect(compared()).toMatchObject([
        { alignment: 'absolute' },
        { alignment: 'relative', event_anchor_kind: 'inoculation' },
      ]);
      expect(onFallback).toHaveBeenCalledWith('inoculation');
    }
  );

  it('keeps the notice through the reload its own alignment change starts', async () => {
    vi.useFakeTimers();
    api.on('post', COMPARE, inTurn(weeksApartResponse(), response()));
    const { result } = renderHook(
      () => {
        const [alignment, setAlignment] = useState<CompareAlignment>('clock');
        return {
          alignment,
          data: useComparisonData(
            { runIds: [RUN_A, RUN_B], metrics: ['ph'], alignment },
            usePinnedSnapshot(undefined),
            setAlignment
          ),
        };
      },
      { wrapper: TestAuthProvider }
    );
    await advance(0);
    await advance(2000);

    expect(compared()).toHaveLength(3);
    expect(result.current.alignment).toBe('inoculation');
    expect(result.current.data).toMatchObject({ loading: false, fallbackNotice: SPAN_NOTICE });
  });

  it('clears the notice when other runs are loaded before the fallback reload', async () => {
    vi.useFakeTimers();
    api.on('post', COMPARE, inTurn(weeksApartResponse(), response()));
    const { result, rerender } = compare({ runIds: [RUN_A, RUN_B], alignment: 'clock' });
    await advance(0);
    expect(result.current.fallbackNotice).toBe(SPAN_NOTICE);

    rerender({ runIds: [RUN_A] });
    await advance(2000);

    expect(compared().at(-1)).toMatchObject({ run_ids: [RUN_A] });
    expect(result.current).toMatchObject({ loading: false, fallbackNotice: null });
  });

  it('leaves a clock response that plots alone', async () => {
    const onFallback = vi.fn();
    api.on('post', COMPARE, clockResponse({ [RUN_A]: ['2026-08-18T00:00:00Z'] }));
    const { result } = compare({ alignment: 'clock' }, onFallback);

    await waitFor(() => expect(result.current.comparison).not.toBeNull());
    expect(compared()).toHaveLength(1);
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
    expect(shouldFallbackToRelativeAlignment(response({ alignment: CLOCK, series: [] }))).toBe(
      false
    );
  });
});

describe('input revisions', () => {
  const conflict = () => refusal(409, { code: 'comparison_revision_mismatch' });
  const snapshot = {
    series_representation: 'acquisition-v1' as const,
    input_revisions: [{ run_id: RUN_A, data_revision: '0' }],
    catalog_fingerprint: CATALOG,
    fingerprint: 'b'.repeat(64),
  };

  it('reloads on a cross-tab revision and ignores an older in-flight cohort', async () => {
    let latestRevision = '0';
    serveRevisions(() => latestRevision);
    const older = deferredBody<RunComparisonResponse>();
    const newer = deferredReply<RunComparisonResponse>();
    api.on('post', COMPARE, inTurn(revisionResponse('0'), older.response, newer.promise));
    const { result } = compare();
    await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('0'.repeat(64)));

    for (const [index, revision] of ['1', '2'].entries()) {
      latestRevision = revision;
      act(() => broadcastRevision(revision));
      await waitFor(() => expect(compared()).toHaveLength(index + 2));
      expect(result.current.comparison?.fingerprint).toBe('0'.repeat(64));
    }

    await act(async () => newer.resolve(revisionResponse('2')));
    await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('2'.repeat(64)));
    await deliverLate(older, revisionResponse('1'));
    expect(result.current.comparison?.fingerprint).toBe('2'.repeat(64));
    expect(result.current.error).toBeNull();
  });

  it('discovers and pins fresh inputs on focus and reconnect, and says nothing', async () => {
    let revision = '0';
    serveRevisions(() => revision);
    const { result } = compare();
    await waitFor(() => expect(result.current.comparison).not.toBeNull());

    for (const event of ['focus', 'online']) {
      revision = String(Number(revision) + 1);
      act(() => void window.dispatchEvent(new Event(event)));
      await waitFor(() =>
        expect(compared().at(-1)).toMatchObject({
          expected_revisions: [{ run_id: RUN_A, expected_data_revision: revision }],
          expected_catalog_fingerprint: CATALOG,
        })
      );
      await waitFor(() => expect(result.current.loading).toBe(false));
    }
    expect(result.current.error).toBeNull();
    expect(result.current.comparison).not.toBeNull();
  });

  it('reads every revision in one list call and the catalog from one run', async () => {
    serveRevisions((id) => (id === RUN_A ? '3' : '5'));
    const { result } = compare({ runIds: [RUN_A, RUN_B] });
    await waitFor(() => expect(result.current.comparison).not.toBeNull());

    expect(api.requests.map(({ method, path }) => `${method} ${path}`).sort()).toEqual([
      'get /api/runs',
      `get /api/runs/${RUN_A}`,
      `post ${COMPARE}`,
    ]);
    const { query } = api.lastRequest('get', '/api/runs');
    expect(query.getAll('ids')).toEqual([RUN_A, RUN_B]);
    expect(query.get('limit')).toBe('2');
    expect(query.getAll('status')).toContain('archived');
    expect(compared()).toMatchObject([
      {
        expected_revisions: [
          { run_id: RUN_A, expected_data_revision: '3' },
          { run_id: RUN_B, expected_data_revision: '5' },
        ],
        expected_catalog_fingerprint: CATALOG,
      },
    ]);
  });

  it('says a selected run is gone instead of comparing without it', async () => {
    api.on('get', '/api/runs', {
      runs: [runListItemFixture({ id: RUN_A, data_revision: '0' })],
      total: 1,
      limit: 2,
      offset: 0,
    });
    const { result } = compare({ runIds: [RUN_A, RUN_B] });

    await waitFor(() =>
      expect(result.current.error).toBe('One of the selected runs is no longer available.')
    );
    expect(compared()).toEqual([]);
  });

  it('rediscovers both identities and replots after a comparison revision conflict', async () => {
    let current = { revision: '0', catalog: CATALOG };
    serveRevisions(() => current.revision);
    api.on('get', '/api/runs/{run_id}', () =>
      runDetailFixture({ id: RUN_A, catalog_fingerprint: current.catalog })
    );
    api.on(
      'post',
      COMPARE,
      inTurn<RunComparisonResponse>(() => {
        current = { revision: '1', catalog: 'c'.repeat(64) };
        return conflict();
      }, revisionResponse('1'))
    );
    const { result } = compare();

    await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('1'.repeat(64)));
    expect(compared().slice(1)).toMatchObject([
      {
        expected_revisions: [{ run_id: RUN_A, expected_data_revision: '1' }],
        expected_catalog_fingerprint: 'c'.repeat(64),
      },
    ]);
    expect(result.current.error).toBeNull();
  });

  it('reports an expired shared snapshot before an explicit refresh loads current inputs', async () => {
    api.on('post', COMPARE, inTurn<RunComparisonResponse>(conflict, response()));
    const { result } = compare({ snapshot });

    await waitFor(() => expect(result.current.error).toContain('shared comparison is out of date'));
    expect(api.requestsTo('get', '/api/runs/{run_id}')).toEqual([]);
    expect(result.current.comparison).toBeNull();

    act(() => result.current.reload());
    await waitFor(() => expect(result.current.comparison).not.toBeNull());
    expect(api.requestsTo('get', '/api/runs/{run_id}')).toHaveLength(1);
  });

  describe.each<[string, () => void]>([
    ['window focus', () => window.dispatchEvent(new Event('focus'))],
    ['reconnecting', () => window.dispatchEvent(new Event('online'))],
    ['a cross-tab revision', () => broadcastRevision('1')],
  ])('on %s', (_, signal) => {
    const pinnedRequest = {
      expected_revisions: [{ run_id: RUN_A, expected_data_revision: '0' }],
      expected_catalog_fingerprint: CATALOG,
    };

    async function signalAndSettle() {
      await act(async () => {
        signal();
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
    }

    it('keeps the conflict on a pinned link until an explicit refresh', async () => {
      serveRevisions(() => '1');
      api.on('post', COMPARE, inTurn<RunComparisonResponse>(conflict, revisionResponse('1')));
      const { result } = compare({ snapshot });
      await waitFor(() => expect(result.current.error).toContain('out of date'));

      await signalAndSettle();
      expect(result.current.error).toContain('out of date');
      expect(result.current.comparison).toBeNull();
      expect(compared()).toMatchObject([pinnedRequest]);

      act(() => result.current.reload());
      await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('1'.repeat(64)));
      expect(result.current.error).toBeNull();
      expect(compared().slice(1)).toMatchObject([
        { expected_revisions: [{ run_id: RUN_A, expected_data_revision: '1' }] },
      ]);
    });

    it('lets a pinned load in flight finish on its reviewed capture', async () => {
      serveRevisions(() => '1');
      const pinned = deferredReply<RunComparisonResponse>();
      api.on('post', COMPARE, inTurn(pinned.promise, revisionResponse('1')));
      const { result } = compare({ snapshot });
      await waitFor(() => expect(compared()).toHaveLength(1));

      await signalAndSettle();
      await act(async () => pinned.resolve(response({ fingerprint: snapshot.fingerprint })));
      await waitFor(() =>
        expect(result.current.comparison?.fingerprint).toBe(snapshot.fingerprint)
      );
      expect(compared()).toMatchObject([pinnedRequest]);
    });

    it('keeps a loaded pinned comparison, and follows the data again after a refresh', async () => {
      let revision = '0';
      serveRevisions(() => revision);
      api.on('post', COMPARE, () =>
        revision === '0'
          ? response({ fingerprint: snapshot.fingerprint })
          : revisionResponse(revision)
      );
      const { result } = compare({ snapshot });
      await waitFor(() => expect(result.current.comparison).not.toBeNull());

      await signalAndSettle();
      expect(compared()).toMatchObject([pinnedRequest]);

      act(() => result.current.reload());
      await waitFor(() => expect(compared()).toHaveLength(2));
      await waitFor(() => expect(result.current.loading).toBe(false));

      revision = '1';
      act(signal);
      await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('1'.repeat(64)));
    });

    it('rereads an unpinned comparison', async () => {
      let revision = '0';
      serveRevisions(() => revision);
      api.on('post', COMPARE, () => revisionResponse(revision));
      const { result } = compare();
      await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('0'.repeat(64)));

      revision = '1';
      act(signal);
      await waitFor(() => expect(result.current.comparison?.fingerprint).toBe('1'.repeat(64)));
    });
  });

  it.each([
    ['without a calculation version', snapshot],
    [
      'from an earlier calculation version',
      { ...snapshot, series_representation: 'acquisition-v2' as const, calculation_version: 1 },
    ],
  ])('asks for a refresh when unchanged inputs open a link %s', async (_, saved) => {
    const pinned = parseComparisonSnapshot(JSON.stringify(saved));
    expect(pinned).toEqual(saved);
    api.on('post', COMPARE, response({ calculation_version: 2, fingerprint: 'c'.repeat(64) }));
    const { result } = compare({ snapshot: pinned });

    await waitFor(() =>
      expect(result.current.error).toBe(
        'This shared comparison no longer matches its saved parameters. Refresh to load the current comparison.'
      )
    );
    expect(result.current.comparison).toBeNull();
    expect(compared()).toHaveLength(1);

    act(() => result.current.reload());
    await waitFor(() => expect(result.current.comparison?.calculation_version).toBe(2));
    expect(result.current.error).toBeNull();
  });
});
