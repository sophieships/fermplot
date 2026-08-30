// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/api/errors';
import type { CohortPanel } from '../lib/compare-cohort';
import { cohortBundleCsv, cohortPanelCsv } from '../lib/compare-export';
import {
  aggregateSamples,
  columnHeaderText,
  columnKey,
  defaultSummaryColumns,
  parseCompareColumns,
  serializeCompareColumns,
} from '../lib/compare-summary';
import { formatComparisonError, formatStrictComparisonError } from '../lib/comparison-errors';
import {
  cohortLabel,
  MAX_RECENT_COHORTS,
  openedAgo,
  readRecentCohorts,
  rememberCohort,
} from '../lib/recent-cohorts';

const SAMPLES = [
  { hours: 0, value: 1 },
  { hours: 12, value: 9 },
  { hours: 24, value: null },
  { hours: 36, value: 5 },
];

describe('aggregateSamples', () => {
  it('reduces the series the way the column says', () => {
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'last' })).toBe(5);
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'max' })).toBe(9);
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'min' })).toBe(1);
    expect(aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'mean' })).toBe(5);
  });

  // A gap is an hour nobody measured, not a zero — counting it would pull every mean on
  // the table toward a number the instrument never recorded.
  it('skips gaps rather than counting them as zero', () => {
    expect(
      aggregateSamples(
        [
          { hours: 0, value: 4 },
          { hours: 1, value: null },
        ],
        {
          metricCode: 'titer',
          aggregation: 'mean',
        }
      )
    ).toBe(4);
  });

  // Rule 1: no reading is invented between two the instrument took.
  it('reads `at t` off the nearest recorded sample', () => {
    expect(
      aggregateSamples(SAMPLES, { metricCode: 'titer', aggregation: 'at_t', atHours: 14 })
    ).toBe(9);
  });

  it('has no answer for a series with nothing in it', () => {
    expect(aggregateSamples([], { metricCode: 'titer', aggregation: 'last' })).toBeNull();
  });
});

describe('columnHeaderText', () => {
  // metric · mono unit · aggregation — never `Titer [g/L] (Last)`.
  it('names the aggregation after the unit', () => {
    expect(columnHeaderText('Titer', 'g/L', { metricCode: 'titer', aggregation: 'last' })).toBe(
      'Titer g/L · last'
    );
  });

  it('shows no unit for a metric that has none by nature', () => {
    expect(columnHeaderText('pH', null, { metricCode: 'ph', aggregation: 'max' })).toBe('pH · max');
  });

  it('states the hour an `at t` column is read at', () => {
    expect(
      columnHeaderText('Titer', 'g/L', { metricCode: 'titer', aggregation: 'at_t', atHours: 186 })
    ).toBe('Titer g/L · at t 186 h');
  });
});

describe('compare columns in the URL', () => {
  it('round-trips through `?cols=`', () => {
    const columns = [
      { metricCode: 'titer', aggregation: 'last' as const },
      { metricCode: 'ph', aggregation: 'at_t' as const, atHours: 186 },
    ];

    expect(parseCompareColumns(serializeCompareColumns(columns))).toEqual(columns);
  });

  // A hand-edited or stale URL loses a column, never the table.
  it('drops an entry it cannot read rather than failing the page', () => {
    expect(parseCompareColumns('titer:last,ph:nonsense,,od_600:max')).toEqual([
      { metricCode: 'titer', aggregation: 'last' },
      { metricCode: 'od_600', aggregation: 'max' },
    ]);
  });

  it('de-duplicates, so a link naming a column twice adds it once', () => {
    expect(parseCompareColumns('titer:last,titer:last')).toHaveLength(1);
  });

  it('keys an `at t` column by its hour, so two of them are two columns', () => {
    expect(columnKey({ metricCode: 'ph', aggregation: 'at_t', atHours: 24 })).not.toBe(
      columnKey({ metricCode: 'ph', aggregation: 'at_t', atHours: 48 })
    );
  });

  it('opens on the first few plotted metrics at their last value', () => {
    expect(defaultSummaryColumns(['a', 'b', 'c', 'd'])).toEqual([
      { metricCode: 'a', aggregation: 'last' },
      { metricCode: 'b', aggregation: 'last' },
      { metricCode: 'c', aggregation: 'last' },
    ]);
  });
});

const TITER_PANEL = {
  code: 'titer',
  name: 'Titer',
  unit: 'g/L',
  series: [
    {
      runId: 'a',
      runName: 'run_a, first',
      slot: 0,
      dashed: false,
      unit: 'g/L',
      pointCount: 2,
      originalPointCount: 2,
      downsampled: false,
      points: [],
      assayPoints: [],
      samples: [
        { hours: 0, value: 1, quality: 'good' as const },
        { hours: 12, value: 2, quality: 'good' as const },
      ],
    },
    {
      runId: 'b',
      runName: 'run_b',
      slot: 1,
      dashed: false,
      unit: 'g/L',
      pointCount: 1,
      originalPointCount: 1,
      downsampled: false,
      points: [],
      assayPoints: [],
      samples: [{ hours: 0, value: 3, quality: 'good' as const }],
    },
  ],
  excluded: [],
  converted: [],
  yDomain: [0, 4] as [number, number],
  offline: false,
} satisfies CohortPanel;

describe('cohortPanelCsv', () => {
  it('writes one column per run, with the unit in the header once', () => {
    const rows = cohortPanelCsv(TITER_PANEL, 'inoculation').split('\n');

    expect(rows[0]).toBe('t_hours_from_inoculation,"run_a, first (g/L)",run_b (g/L)');
    expect(rows[1]).toBe('0,1,3');
  });

  // A run that stopped before this t has no reading here, and a 0 would be read as one.
  it('leaves a cell empty where a run had stopped, never zero', () => {
    expect(cohortPanelCsv(TITER_PANEL, 'inoculation').split('\n')[2]).toBe('12,2,');
  });
});

// A second panel, dimensionless and sampled at an hour the first one has no reading at:
// together the two prove the join is on time across panels, not per panel.
const ACIDITY_PANEL = {
  code: 'ph',
  name: 'Acidity',
  unit: null,
  series: [
    {
      runId: 'a',
      runName: 'run_a, first',
      slot: 0,
      dashed: false,
      unit: null,
      pointCount: 2,
      originalPointCount: 2,
      downsampled: false,
      points: [],
      assayPoints: [],
      samples: [
        { hours: 0, value: 7, quality: 'good' as const },
        { hours: 6, value: 6.9, quality: 'good' as const },
      ],
    },
  ],
  excluded: [],
  converted: [],
  yDomain: [6, 8] as [number, number],
  offline: false,
} satisfies CohortPanel;

// Hours since the Unix epoch, which is what a Clock-time sample carries — the shape that
// used to print `496012.5` under a column headed `t_hours`.
const CLOCK_PANEL = {
  ...TITER_PANEL,
  series: [
    {
      ...TITER_PANEL.series[0],
      samples: [
        {
          hours: Date.parse('2026-08-24T00:00:00Z') / 3_600_000,
          value: 1,
          quality: 'good' as const,
        },
      ],
    },
  ],
} satisfies CohortPanel;

describe('the CSV time column', () => {
  // A column of hours means nothing without its origin, and the origin is the alignment.
  it('names the anchor the hours are measured from', () => {
    expect(cohortPanelCsv(TITER_PANEL, 'induction').split('\n')[0]).toMatch(
      /^t_hours_from_induction,/
    );
    expect(cohortBundleCsv([TITER_PANEL], 'induction').split('\n')[0]).toMatch(
      /^t_hours_from_induction,/
    );
  });

  // Epoch hours are a true number under a name no reader can use. Clock time is a
  // timestamp, so the column is one.
  it('writes clock time as an ISO timestamp, not as hours since the epoch', () => {
    const rows = cohortPanelCsv(CLOCK_PANEL, 'clock').split('\n');

    expect(rows[0]).toMatch(/^timestamp_utc,/);
    expect(rows[1]).toBe('2026-08-24T00:00:00.000Z,1');
    expect(cohortBundleCsv([CLOCK_PANEL], 'clock').split('\n')[1]).toMatch(
      /^2026-08-24T00:00:00\.000Z,/
    );
  });
});

describe('cohortBundleCsv', () => {
  // The header is the whole contract of a bundle: a column names its metric, its unit and
  // its run, because a cohort file mixes all three and a bare run name would not say
  // which panel the numbers came off.
  it('heads every column with the metric, its unit and the run', () => {
    expect(cohortBundleCsv([TITER_PANEL, ACIDITY_PANEL], 'inoculation').split('\n')[0]).toBe(
      // Quoted where the run name holds a comma; no `(unit)` on the metric that has none.
      't_hours_from_inoculation,"Titer (g/L) — run_a, first",Titer (g/L) — run_b,"Acidity — run_a, first"'
    );
  });

  it('keys rows by time across every panel, leaving the gaps empty', () => {
    const rows = cohortBundleCsv([TITER_PANEL, ACIDITY_PANEL], 'inoculation').split('\n');

    expect(rows.slice(1)).toEqual([
      '0,1,3,7',
      // An hour only the pH panel recorded: the titer columns are empty, not zero.
      '6,,,6.9',
      '12,2,,',
    ]);
  });
});

describe('recent cohorts', () => {
  it('names a cohort after the experiment its runs share', () => {
    // The count is the row's, not the label's, or a row reads "… · 2 runs   2 runs".
    expect(cohortLabel(['fp-mab-411_singapore_1000', 'fp-mab-411_singapore_1001'])).toBe(
      'fp-mab-411_singapore'
    );
    // A prefix that already ends at a separator keeps the whole token before it.
    expect(cohortLabel(['run_1001_clean', 'run_1001_dropout'])).toBe('run_1001');
    expect(cohortLabel(['EXP-4411-A', 'EXP-4411-B'])).toBe('EXP-4411');
  });

  // The corpus cohort: the shared characters are "run_100", which is a run number that
  // does not exist. A count is the honest answer.
  it('never names a cohort after half a token', () => {
    expect(cohortLabel(['run_1001', 'run_1002', 'run_1006'])).toBe('3 runs');
  });

  it('falls back to a count when the runs share nothing worth printing', () => {
    expect(cohortLabel(['alpha', 'beta'])).toBe('2 runs');
  });

  it('says how long ago in the words the rows use', () => {
    const now = Date.UTC(2026, 7, 26, 12, 0, 0);
    expect(openedAgo(now - 2 * 86_400_000, now)).toBe('opened 2 days ago');
    expect(openedAgo(now - 3 * 3_600_000, now)).toBe('opened 3 hours ago');
    expect(openedAgo(now - 30 * 86_400_000, now)).toBe('opened 4 weeks ago');
  });
});

describe('recent cohorts in storage', () => {
  const STORAGE_KEY = 'fermplot.compare.recent-cohorts';
  const entry = (runIds: string[], openedAt = 1) => ({
    runIds,
    metrics: null,
    preset: 'growth',
    alignment: 'inoculation' as const,
    openedAt,
    label: runIds.join('+'),
  });

  // The shared setup replaces `localStorage` with stubs that store nothing — fine for a
  // component that only has to not crash, useless for the module whose whole job is
  // persistence. This block gets a real one.
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.spyOn(window.localStorage, 'getItem').mockImplementation((key) => store.get(key) ?? null);
    vi.spyOn(window.localStorage, 'setItem').mockImplementation((key, value) => {
      store.set(key, String(value));
    });
    vi.spyOn(window.localStorage, 'clear').mockImplementation(() => store.clear());
  });

  afterEach(() => vi.restoreAllMocks());

  it('puts the newest first and caps the list at five', () => {
    for (let index = 0; index < 7; index += 1) rememberCohort(entry([`run-${index}`, 'run-x']));

    const stored = readRecentCohorts();
    expect(stored).toHaveLength(MAX_RECENT_COHORTS);
    expect(stored[0].runIds).toEqual(['run-6', 'run-x']);
    expect(stored.at(-1)?.runIds).toEqual(['run-2', 'run-x']);
  });

  // The same runs reopened is the same row, whatever order they were added in — otherwise
  // one cohort visited twice fills the list on its own.
  it('treats the same run set as one row, however it is ordered', () => {
    rememberCohort(entry(['a', 'b']));
    rememberCohort(entry(['b', 'a']));

    expect(readRecentCohorts()).toHaveLength(1);
  });

  // The list is a convenience, so every read is total: a corrupt or foreign value is
  // dropped rather than repaired, and the empty state simply shows no recent cohorts.
  it('drops a stored value it cannot read rather than throwing', () => {
    window.localStorage.setItem(STORAGE_KEY, 'not json at all');
    expect(readRecentCohorts()).toEqual([]);

    window.localStorage.setItem(STORAGE_KEY, JSON.stringify([{ runIds: [], label: 42 }]));
    expect(readRecentCohorts()).toEqual([]);

    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ nope: true }));
    expect(readRecentCohorts()).toEqual([]);
  });

  it('answers with the list as it now stands, so a caller need not read it back', () => {
    expect(rememberCohort(entry(['a', 'b']))[0].runIds).toEqual(['a', 'b']);
  });
});

describe('formatComparisonError', () => {
  const apiError = (status: number, body: unknown) => new APIError(status, 'Not Found', body);

  // A 404 for an unreadable run carries `{code}` and no message. Falling through to the
  // strict-compat default told the reader their units disagreed when the run was simply
  // not there.
  it('humanises a bare code rather than claiming a compatibility failure', () => {
    expect(
      formatComparisonError(apiError(404, { detail: { code: 'comparison_runs_not_found' } }))
    ).toBe('Comparison runs not found');
  });

  it('keeps the strict payload’s own message and its warnings', () => {
    expect(
      formatComparisonError(
        apiError(422, {
          detail: {
            message: 'Comparison compatibility check failed',
            warnings: [{ code: 'unit_mismatch', message: "Metric 'titer' has multiple units" }],
          },
        })
      )
    ).toBe(
      "Comparison compatibility check failed: unit_mismatch: Metric 'titer' has multiple units"
    );
  });

  // FastAPI's request validation answers with an *array* of errors, which is not the
  // strict-compat check — so the prefix says the request was wrong, not the units.
  it('names a validation array as a bad request, not a compatibility failure', () => {
    expect(
      formatComparisonError(
        apiError(422, {
          detail: [
            {
              loc: ['body', 'run_ids'],
              msg: 'List should have at least 2 items',
              type: 'too_short',
            },
            { code: 'max_points_per_series', msg: 'Input should be less than 20000' },
          ],
        })
      )
    ).toBe(
      'Invalid comparison request: List should have at least 2 items; ' +
        'max_points_per_series: Input should be less than 20000'
    );
  });

  it('reads an array of bare strings, which FastAPI also sends', () => {
    expect(formatComparisonError(apiError(422, { detail: ['run_ids is required'] }))).toBe(
      'Invalid comparison request: run_ids is required'
    );
  });

  // An array of things none of which say anything is not a message; the caller falls back
  // to the exception rather than printing an empty prefix.
  it('declines an array it cannot read a single word out of', () => {
    expect(
      formatStrictComparisonError(apiError(422, { detail: [{ loc: ['body'] }, 42, null] }))
    ).toBeNull();
  });

  it('passes a plain HTTPException string straight through', () => {
    expect(formatComparisonError(apiError(400, { detail: 'Runs must share a workspace' }))).toBe(
      'Runs must share a workspace'
    );
  });

  it('falls back to the exception’s own words when there is no detail to read', () => {
    expect(formatComparisonError(new Error('Network error'))).toBe('Network error');
    expect(formatComparisonError(apiError(500, { detail: null }))).toBe('API Error: 500 Not Found');
  });
});
