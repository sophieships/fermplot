import { acquisitionLabel, descriptorIdentity } from '@/lib/series-identity';
import type { RunQualityExclusion } from '@/lib/validation/runs.schema';

export function QualityExclusionNotice({
  exclusions,
  runNames,
}: {
  exclusions: readonly RunQualityExclusion[];
  runNames?: ReadonlyMap<string, string>;
}) {
  if (exclusions.length === 0) return null;
  const count = exclusions.reduce((total, entry) => total + entry.count, 0);
  return (
    <details className="rounded-md border px-3 py-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer font-medium">
        {count.toLocaleString()} rows excluded by quality
      </summary>
      <ul className="mt-2 space-y-1">
        {exclusions.map((entry) => (
          <li key={JSON.stringify([descriptorIdentity(entry.descriptor), entry.quality])}>
            {runNames ? `${runNames.get(entry.run_id) ?? entry.run_id} · ` : ''}
            {entry.variable_name} · {acquisitionLabel(entry.descriptor)} ({entry.unit ?? 'no unit'}
            ): {entry.count.toLocaleString()} {entry.quality} rows excluded
          </li>
        ))}
      </ul>
    </details>
  );
}
