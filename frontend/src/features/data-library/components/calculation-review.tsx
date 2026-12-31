import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type { Metric, MetricApproval } from '@/lib/api/endpoints/metrics';
import { humanizeCode } from '@/lib/status';
import { useMetricMutations } from '../hooks/use-metric-mutations';

type Review = NonNullable<Metric['calculation']>;
const missingUnits = {
  withhold: 'Exclude readings without a unit',
  adopt_canonical: 'Use the default unit',
} as const;

export function CalculationReview({
  metric,
  review,
  canManage,
}: {
  metric: Metric;
  review: Review;
  canManage: boolean;
}) {
  const [choice, setChoice] = useState<MetricApproval['absent_unit']>('withhold');
  const { approve } = useMetricMutations();
  const approved = review.status === 'approved';
  const digest = review.review_digest;
  return (
    <section className="space-y-3 rounded-md border p-4 text-sm">
      <h3 className="font-medium">
        {approved ? 'Approved for calculations' : 'Not approved for calculations'}
      </h3>
      {review.unit && (
        <dl className="grid grid-cols-2 gap-2">
          <div>
            <dt className="text-muted-foreground">Default unit</dt>
            <dd>{review.unit}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Dimension</dt>
            <dd>{review.dimension ? humanizeCode(review.dimension) : '—'}</dd>
          </div>
          {review.conversion && (
            <div className="col-span-2">
              <dt className="text-muted-foreground">Conversion to base unit</dt>
              <dd>{review.conversion}</dd>
            </div>
          )}
          {review.source_units && (
            <div className="col-span-2">
              <dt className="text-muted-foreground">Approved file units</dt>
              <dd>{review.source_units.join(', ')}</dd>
            </div>
          )}
          {review.absent_unit && (
            <div className="col-span-2">
              <dt className="text-muted-foreground">Unit missing in file</dt>
              <dd>{missingUnits[review.absent_unit]}</dd>
            </div>
          )}
        </dl>
      )}
      {!canManage ? (
        <p>Only an installation administrator can approve metrics.</p>
      ) : !approved && digest ? (
        <>
          <Label htmlFor="missing-unit">Unit missing in file</Label>
          <Select
            value={choice}
            onValueChange={(value) => setChoice(value === 'adopt_canonical' ? value : 'withhold')}
          >
            <SelectTrigger id="missing-unit">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="withhold">{missingUnits.withhold}</SelectItem>
              <SelectItem value="adopt_canonical">Use {review.unit}</SelectItem>
            </SelectContent>
          </Select>
          <Button
            type="button"
            disabled={approve.isPending}
            onClick={() =>
              approve.mutate({
                code: metric.code,
                approval: { review_digest: digest, absent_unit: choice },
              })
            }
          >
            Approve {review.unit} for all workspaces
          </Button>
        </>
      ) : (
        !approved && (
          <p>
            {review.status === 'needs_unit'
              ? 'Edit the metric to set a default unit.'
              : review.status === 'invalid_unit'
                ? 'Correct the unit conversion before approval.'
                : review.status === 'operator_review'
                  ? 'Ask the operator to update the older catalog plan.'
                  : 'Approval requires an active, reviewed numeric metric.'}
          </p>
        )
      )}
    </section>
  );
}
