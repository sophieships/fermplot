import { describe, expect, it } from 'vitest';
import { runDataQueryKey } from '@/features/runs/lib/run-data-query';

describe('runDataQueryKey', () => {
  it('names workspace, revision, selectors, window, and budget', () => {
    expect(
      runDataQueryKey('principal:workspace-a', 'run-a', {
        rev: '7',
        metrics: ['pH', 'do'],
        quality: 'good,suspect',
        start_hours: 12,
        end_hours: 24,
        max_points: 500,
      })
    ).toEqual([
      'run-data',
      'principal:workspace-a',
      'run-a',
      '7',
      {
        metrics: ['pH', 'do'],
        quality: 'good,suspect',
        startHours: 12,
        endHours: 24,
        maxPoints: 500,
      },
    ]);
  });

  it('does not alias a different workspace or revision', () => {
    const selection = { rev: '7' as const };
    expect(runDataQueryKey('p:w-a', 'run-a', selection)).not.toEqual(
      runDataQueryKey('p:w-b', 'run-a', selection)
    );
    expect(runDataQueryKey('p:w-a', 'run-a', selection)).not.toEqual(
      runDataQueryKey('p:w-a', 'run-a', { rev: '8' })
    );
  });
});
