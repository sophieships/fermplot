'use client';

import { Fact } from '@/components/fact';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { ExperimentStatusBadge } from '@/features/experiments/components/experiment-status-badge';
import { plannedUnitLabel } from '@/features/experiments/lib/design-utils';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import { getApiErrorMessage } from '@/lib/error-utils';
import { humanizeCode } from '@/lib/status';
import { isExperimentEditable, isKnownExperimentStatus } from '@/lib/validation/experiments.schema';
import { type UploadDestinationContext, unitEligibility } from '../lib/upload-destination';

/** Why the read context cannot be uploaded into, or null when it can. */
export function destinationContextBlock(context: UploadDestinationContext): string | null {
  if (!isKnownExperimentStatus(context.experiment.status))
    return 'Unknown experiment status. Uploads are unavailable.';
  if (!isExperimentEditable(context.experiment))
    return `${humanizeCode(context.experiment.status)} experiments do not take uploads.`;
  const eligibility = unitEligibility(context.unit);
  if (eligibility === 'retired') return 'This planned unit has been retired. Choose another unit.';
  if (eligibility === 'has_execution')
    return 'This planned unit already has an execution. Choose an empty unit.';
  return null;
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
        <Fact label="Experiment">
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-medium">{experimentDisplayName(context.experiment)}</span>
            <ExperimentStatusBadge status={context.experiment.status} className="h-5 px-2 py-0" />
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
      ) : null}
    </section>
  );
}
