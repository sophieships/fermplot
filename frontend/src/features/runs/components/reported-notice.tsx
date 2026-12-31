import { Link } from '@tanstack/react-router';
import type { RunDataResponse } from '@/lib/api/endpoints/runs';

const reasons: Record<string, string> = {
  mapping_unconfirmed: 'Unconfirmed metric',
  reported_unit_missing: 'No unit in file',
  reported_unit_unresolved: 'Unknown unit',
  unit_evidence_unreviewed: 'Unit needs review',
  evidence_unresolved: 'Unit needs review',
  canonical_unit_missing: 'No catalogue unit',
};

export function ReportedNotice({ data, runId }: { data: RunDataResponse; runId: string }) {
  const notices = new Map<string, Set<string>>();
  function add(reason: string | null | undefined, name: string) {
    if (!reason) return;
    const names = notices.get(reason) ?? new Set<string>();
    names.add(name);
    notices.set(reason, names);
  }
  for (const v of data.reported_variables ?? [])
    add(v.display_only_reason, v.variable_display_name);
  for (const v of data.reported_assays ?? []) add(v.display_only_reason, v.metric_display_name);
  if (!notices.size) return null;
  return (
    <ul className="space-y-1 text-xs text-muted-foreground">
      {[...notices].map(([reason, names]) => (
        <li key={reason}>
          {[...names].join(', ')} · As reported · {reasons[reason]} ·{' '}
          {reason === 'canonical_unit_missing' ||
          reason === 'unit_evidence_unreviewed' ||
          reason === 'evidence_unresolved' ? (
            'Ask an admin to review the catalogue unit'
          ) : (
            <Link
              to="/runs/$id"
              params={{ id: runId }}
              search={{ tab: 'mappings' }}
              className="underline underline-offset-4"
            >
              Review mapping
            </Link>
          )}
        </li>
      ))}
    </ul>
  );
}
