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
  /** Runs the alignment's anchor event could not be found on. */
  missingAnchorRunIds: ReadonlySet<string>;
  /** The anchor the alignment asked for, or null in clock time. */
  eventAnchor: string | null;
  runNames: ReadonlyMap<string, string>;
  diagnostics: readonly ComparisonWarningGroup[];
  /** How many metrics the twelve-panel cap left off. */
  cappedOut: number;
}

/**
 * Everything the grid is true *subject to*, in one line of caption under it.
 *
 * The screen this replaces put each of these in its own alert card above the charts — a
 * "Series downsampled" banner, a permanent Retry, a stack that pushed the figure below the
 * fold. None of them is a condition the reader has to act on: they are the terms the
 * picture is drawn under, which is what a footnote is for. The one thing that *is* a
 * condition — a run that failed to load — is a banner, and it is not here.
 */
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
      {/* Only where a band actually has width. A cohort aligned to induction agrees on
          that moment exactly, so every band collapses to the rule it is — and a sentence
          about spans over six coincident rules describes something not on screen. */}
      {eventBands.some((band) => band.to > band.from) && (
        <span>Event bands span the cohort’s earliest and latest.</span>
      )}
      {/* An unaligned run is drawn on a different clock from the rest, so the sentence
          names it rather than leaving the panels to imply it. */}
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
