import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CohortMobileSheet } from '../components/cohort-mobile-sheet';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import type { CohortPanel } from '../lib/compare-cohort';

/**
 * The sheets on this screen each have their own width from the design, and each of them
 * silently lost it.
 *
 * `SheetContent` writes its per-side rules with a variant prefix
 * (`data-[side=right]:w-3/4`, `data-[side=right]:sm:max-w-sm`), and tailwind-merge only
 * deduplicates utilities whose modifiers match — so a caller's bare `sm:max-w-3xl` did not
 * replace anything, both classes survived, and the narrower base won the cascade. These
 * assert the resolved class list, because that is where the bug was visible and the
 * rendered width in happy-dom is not.
 */
function widthClasses(element: HTMLElement): string[] {
  return [...element.classList].filter((name) => /w-|max-w-/.test(name));
}

const PANEL: CohortPanel = {
  code: 'titer',
  name: 'Titer',
  unit: 'g/L',
  series: [
    {
      runId: 'a',
      runName: 'run_a',
      slot: 0,
      dashed: false,
      unit: 'g/L',
      pointCount: 1,
      originalPointCount: 1,
      downsampled: false,
      points: [],
      assayPoints: [],
      samples: [{ hours: 0, value: 1, quality: 'good' }],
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
    // The base rules are gone rather than merely outranked.
    expect(classes).not.toContain('data-[side=right]:w-3/4');
    expect(classes).not.toContain('data-[side=right]:sm:max-w-sm');
  });

  it('gives View as table the design’s 768, not the base 384', () => {
    render(
      <CohortTableSheet panel={PANEL} xMode="relative" runStartMs={null} onOpenChange={vi.fn()} />
    );

    const classes = widthClasses(screen.getByTestId('cohort-table-sheet'));
    expect(classes).toContain('data-[side=right]:sm:max-w-3xl');
    expect(classes).not.toContain('data-[side=right]:w-3/4');
    expect(classes).not.toContain('data-[side=right]:sm:max-w-sm');
  });
});
