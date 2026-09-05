import { StatusMetaBadge } from '@/components/ui/badge';
import { experimentStatusMeta } from '@/lib/status';

export function ExperimentStatusBadge({
  status,
  className,
}: {
  status: string;
  className?: string;
}) {
  return <StatusMetaBadge meta={experimentStatusMeta(status)} className={className} />;
}
