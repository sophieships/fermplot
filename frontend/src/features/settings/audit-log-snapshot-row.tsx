import { TableCell, TableRow } from '@/components/ui/table';
import type { AuditLogEntry } from '@/lib/api/endpoints/workspace-audit-logs';
import { formatChangeReason } from '@/lib/change-reason';
import { formatJsonSnapshot } from './lib/audit-log-labels';

function SnapshotPanel({
  label,
  value,
}: {
  label: string;
  value: Record<string, unknown> | null;
}): React.ReactElement {
  const formatted = formatJsonSnapshot(value);
  return (
    <div className="min-w-0 space-y-1.5">
      <div className="text-xs font-medium">{label}</div>
      {formatted === null ? (
        <div className="text-muted-foreground bg-muted/40 rounded-md border p-3 font-mono text-xs">
          None
        </div>
      ) : (
        <pre className="bg-muted/40 max-h-80 overflow-auto rounded-md border p-3 font-mono text-xs whitespace-pre-wrap break-all">
          {formatted}
        </pre>
      )}
    </div>
  );
}

export function AuditSnapshotRow({
  entry,
  detailId,
}: {
  entry: AuditLogEntry;
  detailId: string;
}): React.ReactElement {
  return (
    <TableRow id={detailId}>
      <TableCell colSpan={7}>
        <div className="space-y-3 py-2 whitespace-normal">
          <div className="grid gap-4 md:grid-cols-2">
            <SnapshotPanel label="Before" value={entry.before_json} />
            <SnapshotPanel label="After" value={entry.after_json} />
          </div>
          {(entry.change_reason ||
            entry.change_reason_note ||
            entry.ip_address ||
            entry.user_agent) && (
            <dl className="text-muted-foreground flex flex-wrap gap-x-6 gap-y-1 text-xs">
              {entry.change_reason && (
                <div className="flex gap-1.5">
                  <dt className="font-medium">Change reason:</dt>
                  <dd>{formatChangeReason(entry.change_reason)}</dd>
                </div>
              )}
              {entry.change_reason_note && (
                <div className="flex gap-1.5">
                  <dt className="font-medium">Reason note:</dt>
                  <dd className="break-words">{entry.change_reason_note}</dd>
                </div>
              )}
              {entry.ip_address && (
                <div className="flex gap-1.5">
                  <dt className="font-medium">IP address:</dt>
                  <dd className="font-mono">{entry.ip_address}</dd>
                </div>
              )}
              {entry.user_agent && (
                <div className="flex gap-1.5">
                  <dt className="font-medium">User agent:</dt>
                  <dd className="break-all">{entry.user_agent}</dd>
                </div>
              )}
            </dl>
          )}
        </div>
      </TableCell>
    </TableRow>
  );
}
