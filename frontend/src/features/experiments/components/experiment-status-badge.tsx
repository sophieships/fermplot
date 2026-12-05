import type * as React from 'react';
import { StatusMetaBadge } from '@/components/ui/badge';
import { experimentStatusMeta } from '@/lib/status';

export function ExperimentStatusBadge({
  status,
  ...props
}: Omit<React.ComponentProps<typeof StatusMetaBadge>, 'meta'> & { status: string }) {
  return <StatusMetaBadge meta={experimentStatusMeta(status)} {...props} />;
}
