'use client';

import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { MAX_PLOTTED_METRICS } from '@/features/runs/lib/metric-presets';
import type { CompareAlignment } from '../lib/compare-alignment';
import { alignmentAxisNote, alignmentWindowLabel } from '../lib/compare-alignment';
import type { ComparisonWarningGroup } from '../lib/comparison-warnings';

interface CompareAxisNoteProps {
  alignment: CompareAlignment;
  xDomain: readonly [number, number];
  eventBands: readonly MetricPanelEventBand[];
  missingAnchorRunIds: ReadonlySet<string>;
  eventAnchor: string | null;
  runNames: ReadonlyMap<string, string>;
  diagnostics: readonly ComparisonWarningGroup[];
  cappedOut: number;
}

export function CompareAxisNote({
  alignment,
  xDomain,
  eventBands,
  missingAnchorRunIds,
  eventAnchor,
  runNames,
  diagnostics,
  cappedOut,
}: CompareAxisNoteProps) {
  const unaligned = [...missingAnchorRunIds].map((runId) => runNames.get(runId) ?? runId);
  const one = unaligned.length === 1;

  return (
    <p className="mt-3 flex flex-wrap gap-x-2 text-xs text-balance text-muted-foreground">
      <span>
        Shared x-axis: {alignmentAxisNote(alignment)}{' '}
        <span className="font-mono tabular-nums" data-testid="axis-window">
          {alignmentWindowLabel(alignment, xDomain)}
        </span>{' '}
        — every panel holds the same domain and each run stops at its own duration.
      </span>
      {eventBands.some((band) => band.to > band.from) && (
        <span>Event bands span the cohort’s earliest and latest.</span>
      )}
      {unaligned.length > 0 && eventAnchor && (
        <span data-testid="missing-anchor-note">
          {unaligned.join(', ')} {one ? 'has' : 'have'} no {eventAnchor} event and{' '}
          {one ? 'is' : 'are'} drawn from {one ? 'its' : 'their'} own start.
        </span>
      )}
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
