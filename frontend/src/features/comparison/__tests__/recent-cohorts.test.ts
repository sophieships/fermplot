// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  cohortLabel,
  MAX_RECENT_COHORTS,
  openedAgo,
  readRecentCohorts,
  recentCohortLabel,
  rememberCohort,
} from '../lib/recent-cohorts';

describe('recent cohorts', () => {
  it('names a cohort after the experiment its runs share', () => {
    expect(cohortLabel(['fp-mab-411_singapore_1000', 'fp-mab-411_singapore_1001'])).toBe(
      'fp-mab-411_singapore'
    );
    expect(cohortLabel(['run_1001_clean', 'run_1001_dropout'])).toBe('run_1001');
    expect(cohortLabel(['EXP-4411-A', 'EXP-4411-B'])).toBe('EXP-4411');
  });

  it('never names a cohort after half a token', () => {
    expect(cohortLabel(['run_1001', 'run_1002', 'run_1006'])).toBe('3 runs');
  });

  it('falls back to a count when the runs share nothing worth printing', () => {
    expect(cohortLabel(['alpha', 'beta'])).toBe('2 runs');
  });

  it('names a recent cohort after the program its runs share, as the runs list prints it', () => {
    expect(
      recentCohortLabel([
        { name: 'fp-ecp-101_redwood_0001', program: 'FP-ECP-101' },
        { name: 'fp-ecp-101_redwood_0002', program: 'FP-ECP-101' },
      ])
    ).toBe('FP-ECP-101');
  });

  it('names a mixed-program cohort after its run names instead', () => {
    expect(
      recentCohortLabel([
        { name: 'fp-ecp-101_redwood_0001', program: 'FP-ECP-101' },
        { name: 'fp-ecp-101_redwood_0002', program: 'FP-MAB-411' },
      ])
    ).toBe('fp-ecp-101_redwood');
    expect(recentCohortLabel([{ name: 'alpha' }, { name: 'beta', program: null }])).toBe('2 runs');
  });

  it('says how long ago in the words the rows use', () => {
    const now = Date.UTC(2026, 7, 26, 12, 0, 0);
    expect(openedAgo(now - 2 * 86_400_000, now)).toBe('opened 2 days ago');
    expect(openedAgo(now - 3 * 3_600_000, now)).toBe('opened 3 hours ago');
    expect(openedAgo(now - 30 * 86_400_000, now)).toBe('opened 4 weeks ago');
  });
});

describe('recent cohorts in storage', () => {
  const STORAGE_KEY = 'fermplot.signed-in.alice:ws-1.compare.recent-cohorts';
  const entry = (runIds: string[], openedAt = 1) => ({
    runIds,
    metrics: null,
    preset: 'growth',
    alignment: 'inoculation' as const,
    openedAt,
    label: runIds.join('+'),
  });

  // The shared setup stubs `localStorage` to store nothing; this module's job is persistence, so it gets a real one.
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
    for (let index = 0; index < 7; index += 1)
      rememberCohort('alice:ws-1', entry([`run-${index}`, 'run-x']));

    const stored = readRecentCohorts('alice:ws-1');
    expect(stored).toHaveLength(MAX_RECENT_COHORTS);
    expect(stored[0].runIds).toEqual(['run-6', 'run-x']);
    expect(stored.at(-1)?.runIds).toEqual(['run-2', 'run-x']);
  });

  it('treats the same run set as one row, however it is ordered', () => {
    rememberCohort('alice:ws-1', entry(['a', 'b']));
    rememberCohort('alice:ws-1', entry(['b', 'a']));

    expect(readRecentCohorts('alice:ws-1')).toHaveLength(1);
  });

  it('restores a recorded event kind from storage', () => {
    rememberCohort('alice:ws-1', { ...entry(['a', 'b']), alignment: 'event:temperature_shift' });

    expect(readRecentCohorts('alice:ws-1')[0].alignment).toBe('event:temperature_shift');
  });

  it('drops a stored value it cannot read rather than throwing', () => {
    window.localStorage.setItem(STORAGE_KEY, 'not json at all');
    expect(readRecentCohorts('alice:ws-1')).toEqual([]);

    window.localStorage.setItem(STORAGE_KEY, JSON.stringify([{ runIds: [], label: 42 }]));
    expect(readRecentCohorts('alice:ws-1')).toEqual([]);

    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ nope: true }));
    expect(readRecentCohorts('alice:ws-1')).toEqual([]);
  });

  it("shows one principal's cohorts to no other principal or workspace", () => {
    rememberCohort('alice:ws-1', entry(['a', 'b']));

    expect(readRecentCohorts('bob:ws-1')).toEqual([]);
    expect(readRecentCohorts('alice:ws-2')).toEqual([]);
    expect(readRecentCohorts('alice:ws-1')).toHaveLength(1);
  });

  it('answers with the list as it now stands, so a caller need not read it back', () => {
    expect(rememberCohort('alice:ws-1', entry(['a', 'b']))[0].runIds).toEqual(['a', 'b']);
  });
});
