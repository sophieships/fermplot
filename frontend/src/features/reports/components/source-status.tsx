import type { PublicationSourceStatus } from '@/lib/api/endpoints/reports';
import { humanizeCode } from '@/lib/status';

const SOURCE = {
  current: 'Sources current',
  newer: 'Sources newer',
  unavailable: 'Sources unavailable',
};
const DEFINITIONS = { current: 'Definitions current', newer: 'Newer definitions available' };
const EVIDENCE = { current: 'Evidence current', newer: 'Newer evidence available' };

export function SourceStatus({ status }: { status: PublicationSourceStatus }) {
  return (
    <div className="space-y-1 text-sm" aria-label="Source comparison">
      <p>{SOURCE[status.source_state] ?? 'Source status unknown'}</p>
      <p className="text-muted-foreground text-xs">
        {DEFINITIONS[status.definition_state] ?? 'Definition status unknown'} ·{' '}
        {EVIDENCE[status.evidence_state] ?? 'Evidence status unknown'}
      </p>
      {status.reasons.length ? (
        <p className="text-muted-foreground text-xs">
          {status.reasons.map(humanizeCode).join(', ')}
        </p>
      ) : null}
    </div>
  );
}
