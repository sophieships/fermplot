'use client';

import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import { useCurrentUser } from '@/providers/auth-provider';
import { MoveSession } from './experiment-move-session';

export function ExperimentMove({ experiment }: { experiment: ExperimentDetail }) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  if (isSwitching || !capabilities.retains('experiments.move')) return null;
  return (
    <MoveSession
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}`}
      experiment={experiment}
    />
  );
}
