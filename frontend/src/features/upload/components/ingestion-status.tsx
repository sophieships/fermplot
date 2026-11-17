import { StatusMetaBadge } from '@/components/ui/badge';
import { processStatusMeta } from '@/lib/status';

export function IngestionStatus({ status }: { status: string }): React.ReactElement {
  return <StatusMetaBadge meta={processStatusMeta(status)} />;
}
