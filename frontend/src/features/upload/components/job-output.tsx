import { Link } from '@tanstack/react-router';
import type { IngestionJobListItem } from '@/lib/api/endpoints/ingestions';
import { formatCount } from '@/lib/format-number';

/** Job-owned outcomes remain meaningful after a newer generation supersedes them. */
export function JobOutput({ job }: { job: IngestionJobListItem }): React.ReactElement {
  if (job.assay_results_created != null || job.samples_created != null) {
    return (
      <span className="tabular-nums">
        {job.samples_created == null ? '—' : formatCount(job.samples_created)} samples ·{' '}
        {job.assay_results_created == null ? '—' : formatCount(job.assay_results_created)} results
      </span>
    );
  }
  if (job.row_count === null || job.row_count === undefined) {
    return job.rows_processed == null ? (
      <span className="text-muted-foreground">—</span>
    ) : (
      <span className="tabular-nums">{formatCount(job.rows_processed)} processed</span>
    );
  }
  if (job.row_count === 0 && job.status === 'completed') {
    return (
      <Link
        to="/runs/$id"
        params={{ id: job.run_id }}
        search={{ tab: 'mappings' }}
        className="text-primary underline underline-offset-4"
      >
        0 — review mappings
      </Link>
    );
  }
  return <span className="tabular-nums">{formatCount(job.row_count)} readings</span>;
}
