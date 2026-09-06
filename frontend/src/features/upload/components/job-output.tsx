import Link from 'next/link';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';

const NUMBER = new Intl.NumberFormat();

/** Job-owned outcomes remain meaningful after a newer generation supersedes them. */
export function JobOutput({ job }: { job: IngestionJobListItem }): React.ReactElement {
  if (job.assay_results_created != null || job.samples_created != null) {
    return (
      <span className="tabular-nums">
        {job.samples_created == null ? '—' : NUMBER.format(job.samples_created)} samples ·{' '}
        {job.assay_results_created == null ? '—' : NUMBER.format(job.assay_results_created)} results
      </span>
    );
  }
  if (job.row_count === null || job.row_count === undefined) {
    return job.rows_processed == null ? (
      <span className="text-muted-foreground">—</span>
    ) : (
      <span className="tabular-nums">{NUMBER.format(job.rows_processed)} processed</span>
    );
  }
  if (job.row_count === 0 && job.status === 'completed') {
    return (
      <Link
        href={`/runs/${job.run_id}?tab=mappings`}
        className="text-primary underline underline-offset-4"
      >
        0 — review mappings
      </Link>
    );
  }
  return <span className="tabular-nums">{NUMBER.format(job.row_count)} rows</span>;
}
