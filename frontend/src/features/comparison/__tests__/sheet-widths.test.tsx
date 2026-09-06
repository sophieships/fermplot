import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CohortMobileSheet } from '../components/cohort-mobile-sheet';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import type { CohortPanel } from '../lib/compare-cohort';

// tailwind-merge only deduplicates utilities whose modifiers match, so a bare `sm:max-w-3xl`
// did not replace `SheetContent`'s `data-[side=right]:sm:max-w-sm`. The class list is
// asserted because happy-dom has no rendered width.
function widthClasses(element: HTMLElement): string[] {
  return [...element.classList].filter((name) => /w-|max-w-/.test(name));
}

const PANEL: CohortPanel = {
  metricCode: 'titer',
  coordinateKey: 'run_relative',
  coordinateLabel: 'Hours from the persisted run origin',
  canUseRunAnnotations: true,
  code: 'titer',
  name: 'Titer',
  unit: 'g/L',
  series: [
    {
      seriesId: 'a',
      acquisitionId: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor('a'),
      seriesName: 'run_a',
      runId: 'a',
      runName: 'run_a',
      slot: 0,
      dashed: false,
      unit: 'g/L',
      pointCount: 1,
      originalPointCount: 1,
      downsampled: false,
      toleranceHours: 6,
      points: [],
      gapSpans: [],
      assayPoints: [],
      flaggedPoints: [],
      samples: [
        {
          observationOrigin: fixtureOrigin(),
          timestampUtc: null,
          hours: 0,
          value: 1,
          quality: 'good',
          gapAfter: false,
        },
      ],
    },
  ],
  excluded: [],
  converted: [],
  yDomain: [0, 2],
  offline: false,
};

describe('sheet widths survive tailwind-merge', () => {
  it('gives the 375 cohort sheet the design’s 343, not the base 3/4', () => {
    render(
      <CohortMobileSheet
        runs={[{ id: 'a', name: 'run_a', slot: 0, failed: false }]}
        cap={12}
        slotColor={() => 'rgb(0,0,0)'}
        open={true}
        onOpenChange={vi.fn()}
        onRemove={vi.fn()}
        onAddRuns={vi.fn()}
      />
    );

    const classes = widthClasses(screen.getByTestId('cohort-sheet'));
    expect(classes).toContain('data-[side=right]:max-w-[343px]');
    expect(classes).not.toContain('data-[side=right]:w-3/4');
    expect(classes).not.toContain('data-[side=right]:sm:max-w-sm');
  });

  it('gives View as table the design’s 768, not the base 384', () => {
    render(
      <CohortTableSheet
        panel={PANEL}
        xMode="relative"
        clockOriginMs={null}
        onOpenChange={vi.fn()}
      />
    );

    const classes = widthClasses(screen.getByTestId('cohort-table-sheet'));
    expect(classes).toContain('data-[side=right]:sm:max-w-3xl');
    expect(classes).not.toContain('data-[side=right]:w-3/4');
    expect(classes).not.toContain('data-[side=right]:sm:max-w-sm');
  });
});
