import { StatusMetaBadge } from '@/components/ui/badge';
import { processStatusMeta } from '@/lib/status';
import { IngestionJobStatusSchema } from '@/lib/validation/ingestion-status.schema';

export function IngestionStatus({ status }: { status: string }): React.ReactElement {
  const parsed = IngestionJobStatusSchema.safeParse(status);
  return <StatusMetaBadge meta={processStatusMeta(parsed.success ? parsed.data : 'unknown')} />;
}
