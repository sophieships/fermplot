'use client';

import { humanizeCode } from '@/lib/status';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { ExperimentStatusBadge } from '@/features/experiments/components/experiment-status-badge';
import { plannedUnitLabel } from '@/features/experiments/lib/design-utils';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import { getApiErrorMessage } from '@/lib/error-utils';
import {
  experimentAcceptsUploads,
  type UploadDestinationContext,
  unitEligibility,
} from '../lib/upload-destination';

/** Why the read context cannot be uploaded into, or null when it can. */
export function destinationContextBlock(context: UploadDestinationContext): string | null {
  if (!experimentAcceptsUploads(context.experiment.status))
    return `${humanizeCode(context.experiment.status)} studies do not take uploads.`;
  const eligibility = unitEligibility(context.unit);
  if (eligibility === 'retired') return 'This planned unit has been retired. Choose another unit.';
  if (eligibility === 'has_execution')
    return 'This planned unit already has an execution. Choose an empty unit.';
  return null;
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-muted-foreground text-xs">{label}</dt>
      <dd className="mt-px min-w-0 break-words text-sm [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}

export function UploadDestinationReview({
  context,
  loading,
  error,
  fetching,
  onRefresh,
}: {
  context: UploadDestinationContext | undefined;
  loading: boolean;
  error: unknown;
  fetching: boolean;
  onRefresh: () => void;
}) {
  if (error && !context) {
    return (
      <Alert variant="error" className="flex flex-wrap items-center gap-3">
        <AlertDescription className="flex-1">
          Could not load the destination: {getApiErrorMessage(error)}
        </AlertDescription>
        <Button type="button" variant="outline" size="sm" onClick={onRefresh} disabled={fetching}>
          Retry
        </Button>
      </Alert>
    );
  }
  if (loading || !context) {
    return (
      <p role="status" className="text-muted-foreground text-sm">
        Loading the destination context…
      </p>
    );
  }
  const block = destinationContextBlock(context);
  return (
    <section
      aria-labelledby="upload-destination-review-heading"
      className="bg-background space-y-3 rounded-md border p-3"
      data-testid="upload-destination-review"
    >
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h4 id="upload-destination-review-heading" className="text-sm font-medium">
          Destination context
        </h4>
        <span className="flex-1" />
        <Button type="button" variant="outline" size="sm" onClick={onRefresh} disabled={fetching}>
          {fetching ? 'Refreshing…' : 'Refresh context'}
        </Button>
      </div>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
        <Fact label="Study">
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-medium">{experimentDisplayName(context.experiment)}</span>
            <ExperimentStatusBadge status={context.experiment.status} className="h-5 px-2 py-0" />
          </span>
        </Fact>
        <Fact label="Study revision checked on upload">
          <span className="font-mono text-[13px] tabular-nums">
            record {context.experiment.record_revision} · context{' '}
            {context.experiment.context_revision}
          </span>
        </Fact>
        <Fact label="Planned unit">
          {plannedUnitLabel(context.unit)}
          <span className="text-muted-foreground block text-xs">
            Order {context.unit.position} · {humanizeCode(context.unit.sample_role)} ·{' '}
            {humanizeCode(context.unit.design_role)}
            {context.unit.placement ? ` · ${context.unit.placement}` : ''}
          </span>
        </Fact>
        <Fact label="Block / replicates">
          {context.unit.block_label || 'Not declared'} ·{' '}
          {context.unit.replicate_group || 'No group'} · {humanizeCode(context.unit.replicate_kind)}
        </Fact>
        {context.unit.note ? <Fact label="Unit note">{context.unit.note}</Fact> : null}
      </dl>
      {block ? (
        <Alert variant="warning">
          <AlertDescription>{block}</AlertDescription>
        </Alert>
      ) : (
        <p className="text-muted-foreground text-xs">
          The file becomes a new run in this unit only when ingestion succeeds against this study
          revision. The study revision then moves on.
        </p>
      )}
    </section>
  );
}
