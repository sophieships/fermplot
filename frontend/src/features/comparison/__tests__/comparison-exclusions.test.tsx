import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { comparisonResponseFixture } from '@/__tests__/fixtures/run';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { CompareAxisNote } from '../components/compare-axis-note';
import { comparisonExclusions, exclusionSentence } from '../lib/comparison-exclusions';

const RUN_A = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const RUN_B = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const RUN_NAMES = new Map([
  [RUN_A, 'FP-231'],
  [RUN_B, 'FP-232'],
]);

function comparison(missingSeries: RunComparisonResponse['missing_series']): RunComparisonResponse {
  return comparisonResponseFixture({ missing_series: missingSeries });
}

describe('comparisonExclusions', () => {
  it('groups the excluded series by reason and keeps every run once', () => {
    const groups = comparisonExclusions(
      comparison([
        {
          descriptor: null,
          run_id: RUN_B,
          variable_name: 'titer',
          reason: 'missing_anchor',
        },
        {
          descriptor: null,
          run_id: RUN_B,
          variable_name: 'od600',
          reason: 'missing_anchor',
        },
        {
          descriptor: null,
          run_id: RUN_A,
          variable_name: 'pH',
          reason: 'missing_absolute_timestamps',
        },
      ])
    );

    expect(groups).toEqual([
      { reason: 'missing_anchor', runIds: [RUN_B], seriesCount: 2, assayOnly: false },
      { reason: 'missing_absolute_timestamps', runIds: [RUN_A], seriesCount: 1, assayOnly: false },
    ]);
  });

  it('ignores a pair that simply held no numeric measurements', () => {
    expect(
      comparisonExclusions(
        comparison([
          {
            descriptor: null,
            run_id: RUN_A,
            variable_name: 'pH',
            reason: 'no_numeric_measurements',
          },
        ])
      )
    ).toEqual([]);
  });
});

describe('exclusionSentence', () => {
  it('names the anchor a run does not have', () => {
    expect(
      exclusionSentence(
        { reason: 'missing_anchor', runIds: [RUN_B], seriesCount: 1, assayOnly: false },
        RUN_NAMES,
        'inoculation'
      )
    ).toBe('FP-232 has no timed inoculation event and is off this axis.');
  });

  it('counts the series dropped for want of a timestamp', () => {
    expect(
      exclusionSentence(
        {
          reason: 'missing_absolute_timestamps',
          runIds: [RUN_A, RUN_B],
          seriesCount: 3,
          assayOnly: false,
        },
        RUN_NAMES,
        'induction'
      )
    ).toBe(
      'FP-231, FP-232: 3 series have points with no absolute timestamp, so they are left off this axis.'
    );
  });
});

describe('CompareAxisNote', () => {
  it('states what the axis left out instead of claiming every run is aligned', () => {
    render(
      <CompareAxisNote
        exclusions={[
          { reason: 'missing_anchor', runIds: [RUN_B], seriesCount: 1, assayOnly: false },
        ]}
        eventAnchor="inoculation"
        runNames={RUN_NAMES}
        diagnostics={[]}
        cappedOut={0}
      />
    );

    expect(screen.getByTestId('compare-exclusion-missing_anchor')).toHaveTextContent(
      'FP-232 has no timed inoculation event'
    );
    expect(screen.queryByText(/drawn from its own start/)).not.toBeInTheDocument();
  });
});
