'use client';

import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { MAX_PLOTTED_METRICS } from '@/features/runs/lib/metric-presets';
import type { CompareAlignment } from '../lib/compare-alignment';
import { alignmentWindowLabel, seriesFrameAxisNote } from '../lib/compare-alignment';
import type { ComparisonExclusionGroup } from '../lib/comparison-exclusions';
import { exclusionSentence } from '../lib/comparison-exclusions';
import type { ComparisonWarningGroup } from '../lib/comparison-warnings';
import type { RunComparisonSeries } from '@/lib/validation/runs.schema';

interface CompareAxisNoteProps {
  alignment: CompareAlignment;
  seriesFrame: Pick<RunComparisonSeries, 'frame' | 'anchor_event_type'> | null;
  xDomain: readonly [number, number];
  eventBands: readonly MetricPanelEventBand[];
  exclusions: readonly ComparisonExclusionGroup[];
  eventAnchor: string | null;
  runNames: ReadonlyMap<string, string>;
  diagnostics: readonly ComparisonWarningGroup[];
  cappedOut: number;
}

export function CompareAxisNote({
  alignment,
  seriesFrame,
  xDomain,
  eventBands,
  exclusions,
  eventAnchor,
  runNames,
  diagnostics,
  cappedOut,
}: CompareAxisNoteProps) {
  return (
    <p className="mt-3 flex flex-wrap gap-x-2 text-xs text-balance text-muted-foreground">
      <span>
        Time view: {seriesFrameAxisNote(seriesFrame, alignment)}{' '}
        <span className="font-mono tabular-nums" data-testid="axis-window">
          {alignmentWindowLabel(alignment, xDomain)}
        </span>{' '}
        — panels share coordinates only when their recorded origins permit it. Each series stops at
        its own duration.
      </span>
      {eventBands.some((band) => band.to > band.from) && (
        <span>Event bands span the cohort’s earliest and latest.</span>
      )}
      {exclusions.map((group) => (
        <span key={group.reason} data-testid={`compare-exclusion-${group.reason}`}>
          {exclusionSentence(group, runNames, eventAnchor)}
        </span>
      ))}
      {diagnostics.map((group) => (
        <span key={group.code} data-testid={`compare-diagnostic-${group.code}`}>
          {group.summary}
        </span>
      ))}
      {cappedOut > 0 && (
        <span data-testid="metric-cap-note">
          Plotting the first <span className="font-mono tabular-nums">{MAX_PLOTTED_METRICS}</span>{' '}
          metrics; <span className="font-mono tabular-nums">{cappedOut}</span>{' '}
          {cappedOut === 1 ? 'is' : 'are'} not plotted — remove a chip to swap one in.
        </span>
      )}
    </p>
  );
}
