import { useQuery } from '@tanstack/react-query';
import { LoadError } from '@/components/load-error';
import { quantityReviewAPI } from '@/lib/api/endpoints/quantity-review';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { Bounds } from './quantity-plot';

export function QuantityPhase({
  runId,
  revision,
  phaseId,
  onSelect,
}: {
  runId: string;
  revision: DataRevision;
  phaseId: string;
  onSelect: (id: string, bounds: Bounds) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const phases = useQuery({
    queryKey: runKeys.quantityPhases(scopeKey, runId, revision),
    queryFn: ({ signal }) => quantityReviewAPI.quantityPhases(runId, { signal }),
  });
  if (phases.isError)
    return <LoadError error={phases.error} onRetry={() => void phases.refetch()} />;
  const choices = phases.data?.phases.filter(
    (p) => p.end_time_hours != null || p.end_ts_utc != null
  );
  if (!choices?.length) return null;
  return (
    <label className="grid gap-1 text-sm">
      Phase
      <select
        className="h-9 rounded-md border bg-background px-2"
        value={phaseId}
        onChange={(e) => {
          const phase = choices.find((p) => p.id === e.target.value);
          onSelect(e.target.value, [
            String(phase?.start_time_hours ?? ''),
            String(phase?.end_time_hours ?? ''),
          ]);
        }}
      >
        <option value="">Custom window</option>
        {choices.map((p) => (
          <option key={p.id} value={p.id}>
            {p.phase_type} · {p.start_time_hours ?? p.start_ts_utc} –{' '}
            {p.end_time_hours ?? p.end_ts_utc}
          </option>
        ))}
      </select>
    </label>
  );
}
