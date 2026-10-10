'use client';

import { useState } from 'react';
import type { z } from 'zod';
import { Button } from '@/components/ui/button';
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
} from '@/components/ui/alert-dialog';
import {
  metricMappingsAPI,
  type UnitReviewPreviewSchema,
} from '@/lib/api/endpoints/metric-mappings';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunEligibilityExclusion } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

type Preview = z.infer<typeof UnitReviewPreviewSchema>;

export function UnitlessReviewNotice({
  runId,
  exclusions,
  onReviewed,
}: {
  runId: string;
  exclusions: readonly RunEligibilityExclusion[];
  onReviewed: (revision: DataRevision) => void;
}) {
  const { principal } = useCurrentUser();
  const isAdmin = principal?.active_workspace?.role === 'admin';
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [review, setReview] = useState<{ metricId: string; name: string; preview: Preview } | null>(
    null
  );
  const missing = new Map<string, { name: string; count: number }>();
  for (const entry of exclusions) {
    if (entry.ineligibility_reason !== 'reported_unit_missing' || !entry.measurement_type_id)
      continue;
    const previous = missing.get(entry.measurement_type_id);
    missing.set(entry.measurement_type_id, {
      name: entry.variable_name ?? 'Unresolved metric',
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
      setError(getApiErrorMessage(err));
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
      setError(getApiErrorMessage(err));
    } finally {
      setPending(false);
    }
  }

  if (missing.size === 0 && !error) return null;
  return (
    <div className="space-y-2 rounded-md border p-3 text-sm">
      {[...missing].map(([id, entry]) => (
        <div key={id} className="flex flex-wrap items-center justify-between gap-2">
          <span>
            {entry.name}: {entry.count.toLocaleString()} observations withheld because the source
            reports no unit.
          </span>
          {isAdmin ? (
            <Button
              size="sm"
              variant="outline"
              disabled={pending}
              onClick={() => void preview(id, entry.name)}
            >
              Review {entry.name} units
            </Button>
          ) : (
            <span className="text-muted-foreground">A workspace admin can review the units.</span>
          )}
        </div>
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
              Confirm only if the listed source columns measure {review?.name} without a unit. This
              approves {review?.preview.observation_count.toLocaleString()} observations for
              plotting and scientific use. Missing units alone do not establish unitless meaning.
              Values and quality flags stay unchanged.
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
  );
}
