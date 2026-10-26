'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { z } from 'zod';
import { EligibilityExclusionNotice } from '@/components/charts/eligibility-exclusion-notice';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { useMetricDetail } from '@/features/data-library/hooks/use-metric-detail';
import {
  metricMappingsAPI,
  type UnitReviewPreviewSchema,
} from '@/lib/api/endpoints/metric-mappings';
import { formatCount } from '@/lib/format-number';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunEligibilityExclusion } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { unitlessReviewError } from '../lib/metric-mapping-write';
import { runKeys } from '../lib/query-keys';

type Preview = z.infer<typeof UnitReviewPreviewSchema>;

function WithheldMetricRow({
  code,
  count,
  isAdmin,
  pending,
  onReview,
}: {
  code: string;
  count: number;
  isAdmin: boolean;
  pending: boolean;
  onReview: (name: string) => void;
}) {
  const { data: metric } = useMetricDetail(code);
  if (!metric) return null;
  const name = metric.display_name;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span>
        {name}: {formatCount(count)} observations withheld because the source reports no unit.
      </span>
      {isAdmin ? (
        <Button size="sm" variant="outline" disabled={pending} onClick={() => onReview(name)}>
          Review {name} units
        </Button>
      ) : (
        <span className="text-muted-foreground">A workspace admin can review the units.</span>
      )}
    </div>
  );
}

export function UnitlessReviewNotice({
  runId,
  exclusions,
  onReviewed,
}: {
  runId: string;
  exclusions: readonly RunEligibilityExclusion[];
  onReviewed: (revision: DataRevision) => void;
}) {
  const { principal, scopeKey } = useCurrentUser();
  const { data: reviewable } = useQuery({
    queryKey: runKeys.unitlessReviewable(scopeKey, runId),
    queryFn: () => metricMappingsAPI.listUnitlessReviewable(runId),
    select: (result) => new Set(result.metric_ids),
  });
  const isAdmin = principal?.active_workspace?.role === 'admin';
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [review, setReview] = useState<{
    metricId: string;
    name: string;
    preview: Preview;
  } | null>(null);
  const missing = new Map<string, { code: string; count: number }>();
  const others: RunEligibilityExclusion[] = [];
  for (const entry of exclusions) {
    if (
      entry.ineligibility_reason !== 'reported_unit_missing' ||
      !entry.measurement_type_id ||
      !entry.variable_name ||
      !reviewable?.has(entry.measurement_type_id)
    ) {
      others.push(entry);
      continue;
    }
    const previous = missing.get(entry.measurement_type_id);
    missing.set(entry.measurement_type_id, {
      code: entry.variable_name,
      count: (previous?.count ?? 0) + entry.count,
    });
  }

  async function preview(metricId: string, name: string) {
    setPending(true);
    setError(null);
    try {
      const result = await metricMappingsAPI.previewUnitless(runId, metricId);
      setReview({ metricId, name, preview: result });
    } catch (err) {
      setError(unitlessReviewError(err));
    } finally {
      setPending(false);
    }
  }

  async function confirm() {
    if (!review) return;
    setPending(true);
    setError(null);
    try {
      const result = await metricMappingsAPI.confirmUnitless(
        runId,
        review.metricId,
        review.preview.manifest_digest
      );
      setReview(null);
      onReviewed(result.data_revision);
    } catch (err) {
      setReview(null);
      setError(unitlessReviewError(err));
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      {(missing.size > 0 || error) && (
        <div className="space-y-2 rounded-md border p-3 text-sm">
          {[...missing].map(([id, entry]) => (
            <WithheldMetricRow
              key={id}
              code={entry.code}
              count={entry.count}
              isAdmin={isAdmin}
              pending={pending}
              onReview={(name) => void preview(id, name)}
            />
          ))}
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
          <AlertDialog
            open={review !== null}
            onOpenChange={(open) => {
              if (!open && !pending) setReview(null);
            }}
          >
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Confirm {review?.name} is unitless</AlertDialogTitle>
                <AlertDialogDescription>
                  Confirm only if the listed source columns measure {review?.name} without a unit.
                  This approves {review ? formatCount(review.preview.observation_count) : null} observations
                  for plotting and scientific use.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <ul className="max-h-40 overflow-auto text-sm">
                {review?.preview.sources.map((source) => (
                  <li key={source}>{source}</li>
                ))}
              </ul>
              <AlertDialogFooter>
                <AlertDialogCancel disabled={pending}>Cancel</AlertDialogCancel>
                <Button disabled={pending} onClick={() => void confirm()}>
                  Confirm unitless
                </Button>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      )}
      <EligibilityExclusionNotice exclusions={others} />
    </>
  );
}
