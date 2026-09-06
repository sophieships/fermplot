import { Badge, StatusBadge } from '@/components/ui/badge';

export function IngestionStatus({ status }: { status: string }): React.ReactElement {
  if (status === 'dead_letter') return <StatusBadge status="failed" />;
  if (status === 'superseded') {
    return (
      <Badge
        variant="status"
        className="border-current/25 bg-status-neutral-bg text-status-neutral"
      >
        Superseded
      </Badge>
    );
  }
  return <StatusBadge status={status} />;
}
