import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { StatusBadge } from '@/components/ui/badge';
import { isKnownExperimentStatus } from '@/lib/validation/experiments.schema';
import type { MembershipReview } from '../hooks/use-binding-reads';
import { runBindingLabel } from '../lib/binding-drafts';
import { confirmationStatus, DESIGN_PAGE_SIZE, plannedUnitLabel } from '../lib/design-utils';
import { DesignPageNav } from './design-controls';

export function BindingReview({ review }: { review: MembershipReview }) {
  const [offset, setOffset] = useState(0);
  return (
    <div className="space-y-3">
      <p className="text-sm">
        Experiment status:{' '}
        <span className="capitalize">
          {isKnownExperimentStatus(review.experiment.status) ? review.experiment.status : 'Unknown'}
        </span>
      </p>
      <ul className="divide-y rounded-md border">
        {review.runs.slice(offset, offset + DESIGN_PAGE_SIZE).map(({ run, unit }) => (
          <li key={run.id} className="space-y-1 p-3 text-sm">
            <Link
              to="/runs/$id"
              params={{ id: run.id }}
              className="text-primary underline underline-offset-4"
            >
              {runBindingLabel(run)}
            </Link>
            <StatusBadge status={run.status} className="ml-2" />
            <p>
              Current experiment:{' '}
              {run.experiment_id === null
                ? 'Unassigned'
                : run.experiment_id === review.experiment.id
                  ? 'This experiment'
                  : 'Another experiment'}
            </p>
            {unit && (
              <p>
                Chosen unit: {plannedUnitLabel(unit)} ·{' '}
                {unit.retired_at
                  ? 'Retired'
                  : unit.confirmation_status
                    ? confirmationStatus[unit.confirmation_status]
                    : unit.current_run_id
                      ? unit.current_run_id === run.id
                        ? 'Assigned to this run'
                        : 'Assigned to another run'
                      : 'Available'}
              </p>
            )}
          </li>
        ))}
      </ul>
      <DesignPageNav
        offset={offset}
        total={review.runs.length}
        label="Latest assignment pages"
        disabled={false}
        onChange={setOffset}
      />
    </div>
  );
}
