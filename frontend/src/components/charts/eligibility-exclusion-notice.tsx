import { formatCount } from '@/lib/format-number';
import { humanizeCode } from '@/lib/status';
import type { RunEligibilityExclusion } from '@/lib/validation/runs.schema';

export function EligibilityExclusionNotice({
  exclusions,
  runNames,
  noun = 'observations',
}: {
  exclusions: readonly RunEligibilityExclusion[];
  runNames?: ReadonlyMap<string, string>;
  noun?: string;
}) {
  if (!exclusions.length) return null;
  const count = exclusions.reduce((total, entry) => total + entry.count, 0);
  return (
    <details className="rounded-md border px-3 py-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer font-medium">
        {formatCount(count)} {noun} withheld before quality filtering
      </summary>
      <ul className="mt-2 space-y-1">
        {exclusions.map((entry, index) => (
          <li
            key={JSON.stringify([
              entry.run_id,
              entry.acquisition_id,
              entry.measurement_type_id,
              entry.unit_id,
              entry.ineligibility_reason,
              index,
            ])}
          >
            {runNames ? `${runNames.get(entry.run_id) ?? entry.run_id} · ` : ''}
            {entry.variable_name ?? 'Unresolved metric'} ·{' '}
            {entry.acquisition_id
              ? `acquisition ${entry.acquisition_id.slice(0, 8)}`
              : 'unresolved acquisition'}
            : {formatCount(entry.count)} · {humanizeCode(entry.ineligibility_reason)}
            {entry.unit ? ` (${entry.unit})` : ''}
          </li>
        ))}
      </ul>
    </details>
  );
}
