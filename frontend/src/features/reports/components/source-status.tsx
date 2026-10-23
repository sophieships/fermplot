import { humanizeCode } from '@/lib/status';
import type { PublicationSourceStatus } from '@/lib/validation/reports.schema';

const SOURCE = {
  current: 'Sources current',
  newer: 'Sources newer',
  unavailable: 'Sources unavailable',
};
export function SourceStatus({ status }: { status: PublicationSourceStatus }) {
  return (
    <div className="space-y-1 text-sm" aria-label="Source comparison">
      <p>{SOURCE[status.source_state]}</p>
      <p className="text-muted-foreground text-xs">
        {status.definition_state === 'newer'
          ? 'Newer definitions available'
          : 'Definitions current'}{' '}
        · {status.evidence_state === 'newer' ? 'Newer evidence available' : 'Evidence current'}
      </p>
      {status.reasons.length ? (
        <p className="text-muted-foreground text-xs">
          {status.reasons.map(humanizeCode).join(', ')}
        </p>
      ) : null}
    </div>
  );
}
