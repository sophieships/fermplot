'use client';

import { MAX_PLOTTED_METRICS } from '@/features/runs/lib/metric-presets';
import type { ComparisonExclusionGroup } from '../lib/comparison-exclusions';
import { exclusionSentence } from '../lib/comparison-exclusions';
import type { ComparisonWarningGroup } from '../lib/comparison-warnings';
import { pluralize } from '@/lib/count-label';

interface CompareAxisNoteProps {
  exclusions: readonly ComparisonExclusionGroup[];
  eventAnchor: string | null;
  runNames: ReadonlyMap<string, string>;
  diagnostics: readonly ComparisonWarningGroup[];
  cappedOut: number;
}

export function CompareAxisNote({
  exclusions,
  eventAnchor,
  runNames,
  diagnostics,
  cappedOut,
}: CompareAxisNoteProps) {
  if (exclusions.length === 0 && diagnostics.length === 0 && cappedOut === 0) return null;
  return (
    <p className="mt-3 flex flex-wrap gap-x-2 text-xs text-balance text-muted-foreground">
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
          {pluralize(cappedOut, 'is', 'are')} not plotted — remove a chip to swap one in.
        </span>
      )}
    </p>
  );
}
