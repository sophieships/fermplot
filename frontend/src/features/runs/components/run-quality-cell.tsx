'use client';

import { QUALITY_META } from '@/lib/status';
import { cn } from '@/lib/utils';
import type { RunSummaryEntry } from '@/lib/validation/runs.schema';

/** The em dash a cell shows when it has no number, never a bare `--`. */
const NO_SUMMARY = '—';

interface RunQualityCellProps {
  summary?: RunSummaryEntry;
  /** True while the summary call is still out, so the cell says nothing rather than "—". */
  loading: boolean;
  /** A run still producing data has no final count; the cell says "so far". */
  running: boolean;
}

/**
 * How clean a run's measurements are, as a glyph and a count.
 *
 * Never colour alone: each glyph is `aria-hidden` and the count beside it carries the
 * meaning, so the cell survives colour blindness and a screen reader alike.
 *
 * A run with no measurements says *why* — "not ingested", or how many mappings are waiting
 * for review — rather than showing three zeroes it does not have. A missing summary is an
 * em dash with its reason in `title`.
 */
export function RunQualityCell({ summary, loading, running }: RunQualityCellProps) {
  if (loading && !summary) {
    return <span className="bg-muted block h-3 w-24 rounded" aria-hidden="true" />;
  }
  if (!summary) {
    return (
      <span className="text-muted-foreground" title="The run summary could not be read.">
        {NO_SUMMARY}
      </span>
    );
  }

  const { good, suspect, bad } = summary.quality;
  if (good + suspect + bad === 0) {
    const reason =
      summary.mappings_to_review > 0
        ? `${summary.mappings_to_review} ${summary.mappings_to_review === 1 ? 'mapping' : 'mappings'} to review`
        : 'Not ingested';
    return (
      <span className="text-muted-foreground text-xs" title="This run holds no curated measurements.">
        {reason}
      </span>
    );
  }

  if (suspect === 0 && bad === 0) {
    return (
      <span className="text-muted-foreground inline-flex items-center gap-1.5 text-xs whitespace-nowrap">
        <Glyph quality="good" />
        {running ? 'Clean so far' : 'Clean'}
      </span>
    );
  }

  return (
    <span className="text-muted-foreground inline-flex items-center gap-1.5 text-xs whitespace-nowrap">
      <Glyph quality="suspect" />
      <span>
        <b className="text-foreground font-medium tabular-nums">{suspect}</b> suspect
      </span>
      <span aria-hidden="true" className="text-muted-foreground/75">
        ·
      </span>
      <Glyph quality="bad" />
      <span>
        <b className="text-foreground font-medium tabular-nums">{bad}</b> bad
      </span>
    </span>
  );
}

function Glyph({ quality }: { quality: 'good' | 'suspect' | 'bad' }) {
  const meta = QUALITY_META[quality];
  return (
    <span aria-hidden="true" className={cn('font-mono text-xs font-bold', meta.textClass)}>
      {meta.glyph}
    </span>
  );
}
