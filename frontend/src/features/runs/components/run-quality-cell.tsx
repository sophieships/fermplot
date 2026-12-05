'use client';

import { Link } from '@tanstack/react-router';
import type { RunSummaryEntry } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { QUALITY_META } from '@/lib/status';
import { cn } from '@/lib/utils';

const NO_SUMMARY = '—';

interface RunQualityCellProps {
  summary?: RunSummaryEntry;
  loading: boolean;
  running: boolean;
}

export function RunQualityCell({ summary, loading, running }: RunQualityCellProps) {
  if (loading && !summary) {
    return <span className="bg-muted block h-3 w-24 rounded" aria-hidden="true" />;
  }
  if (!summary) {
    return (
      // eslint-disable-next-line no-restricted-syntax -- a per-cell tooltip; the runs page shows the summary LoadError.
      <span className="text-muted-foreground" title="The run summary could not be read.">
        {NO_SUMMARY}
      </span>
    );
  }

  const { good, suspect, bad } = summary.quality;
  if (good + suspect + bad === 0) {
    const reason =
      summary.mappings_to_review > 0
        ? `${countLabel(summary.mappings_to_review, 'mapping')} to review`
        : 'Not ingested';
    return (
      <span
        className="text-muted-foreground text-xs"
        title="This run holds no curated measurements."
      >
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
    <Link
      to="/runs/$id"
      params={{ id: summary.run_id }}
      search={{ tab: 'quality' }}
      onClick={(event) => event.stopPropagation()}
      className="text-muted-foreground inline-flex min-h-6 items-center gap-1.5 text-xs whitespace-nowrap underline underline-offset-4"
    >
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
    </Link>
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
