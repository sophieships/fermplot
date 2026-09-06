import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import { CompareAxisNote } from '../components/compare-axis-note';
import { comparisonExclusions, exclusionSentence } from '../lib/comparison-exclusions';

const RUN_A = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const RUN_B = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const RUN_NAMES = new Map([
  [RUN_A, 'FP-231'],
  [RUN_B, 'FP-232'],
]);

function comparison(missingSeries: RunComparisonResponse['missing_series']): RunComparisonResponse {
  return { missing_series: missingSeries } as unknown as RunComparisonResponse;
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
      { reason: 'missing_anchor', runIds: [RUN_B], seriesCount: 2 },
      { reason: 'missing_absolute_timestamps', runIds: [RUN_A], seriesCount: 1 },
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
        { reason: 'missing_anchor', runIds: [RUN_B], seriesCount: 1 },
        RUN_NAMES,
        'inoculation'
      )
    ).toBe(
      'FP-232 has no inoculation event, so it is left off this axis rather than drawn from another origin.'
    );
  });

  it('counts the series dropped for want of a timestamp', () => {
    expect(
      exclusionSentence(
        { reason: 'missing_absolute_timestamps', runIds: [RUN_A, RUN_B], seriesCount: 3 },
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
        alignment="inoculation"
        seriesFrame={{ frame: 'anchor_relative', anchor_event_type: 'inoculation' }}
        xDomain={[0, 48]}
        eventBands={[]}
        exclusions={[{ reason: 'missing_anchor', runIds: [RUN_B], seriesCount: 1 }]}
        eventAnchor="inoculation"
        runNames={RUN_NAMES}
        diagnostics={[]}
        cappedOut={0}
      />
    );

    expect(screen.getByTestId('compare-exclusion-missing_anchor')).toHaveTextContent(
      'FP-232 has no inoculation event'
    );
    expect(screen.queryByText(/drawn from its own start/)).not.toBeInTheDocument();
  });
});

describe('the axis words', () => {
  it('names the frame the series came back in, not the control', () => {
    render(
      <CompareAxisNote
        alignment="inoculation"
        seriesFrame={{ frame: 'run_relative', anchor_event_type: null }}
        xDomain={[0, 48]}
        eventBands={[]}
        exclusions={[]}
        eventAnchor="inoculation"
        runNames={RUN_NAMES}
        diagnostics={[]}
        cappedOut={0}
      />
    );

    expect(screen.getByText(/elapsed hours from each run/)).toHaveTextContent('own start');
  });
});
