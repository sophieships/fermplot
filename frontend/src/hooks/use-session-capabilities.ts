'use client';

import { useRef } from 'react';
import { isAPIError } from '@/lib/api/errors';
import { useQuery } from '@tanstack/react-query';
import { capabilitiesAPI } from '@/lib/api/endpoints/capabilities';
import type { CapabilityName, SessionOperation } from '@/lib/validation/capabilities.schema';
import { useCurrentUser } from '@/providers/auth-provider';

// The reads `session_capabilities` lists while a capability is disabled: history stays
// readable under planning, and the saved graph under artifacts.
const READS_WHILE_DISABLED: ReadonlySet<SessionOperation> = new Set<SessionOperation>([
  'experiments.read',
  'experiments.export',
  'artifacts.read',
  'artifacts.preview',
  'boards.read',
  'templates.read',
  'templates.preview',
]);

function familyOf(operation: SessionOperation): CapabilityName {
  if (operation.startsWith('experiments.')) return 'planning';
  if (operation.startsWith('responses.') || operation.startsWith('response_jobs.'))
    return 'responses';
  if (operation.startsWith('reports.')) return 'reports';
  if (operation.startsWith('screening.')) return 'screening';
  return 'artifacts';
}

export function useSessionCapabilities() {
  const { principal, scopeKey, isSwitching } = useCurrentUser();
  const workspaceId = principal?.active_workspace?.id ?? null;
  const enabled = workspaceId !== null && !isSwitching;
  const query = useQuery({
    queryKey: ['session-capabilities', scopeKey, workspaceId, principal?.active_workspace?.role],
    queryFn: ({ signal }) => capabilitiesAPI.get({ signal, workspaceId }),
    enabled,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  });
  const revokedThrough = useRef(0);
  if (isAPIError(query.error) && [401, 403, 404].includes(query.error.status)) {
    revokedThrough.current = Math.max(revokedThrough.current, query.dataUpdatedAt);
  }
  const retainedData =
    enabled &&
    query.dataUpdatedAt > revokedThrough.current &&
    query.data?.workspace_id === workspaceId &&
    !query.data.context_required
      ? query.data
      : undefined;
  const data = !query.error ? retainedData : undefined;
  function permits(source: typeof data, operation: SessionOperation): boolean {
    const state = source?.capabilities[familyOf(operation)];
    return Boolean(
      state &&
        (READS_WHILE_DISABLED.has(operation) || state.enabled) &&
        state.operations.includes(operation)
    );
  }
  function can(operation: SessionOperation): boolean {
    return permits(data, operation);
  }
  function retains(operation: SessionOperation): boolean {
    return permits(retainedData, operation);
  }
  function capabilityEnabled(capability: CapabilityName): boolean {
    return data?.capabilities[capability].enabled ?? false;
  }
  return {
    can,
    retains,
    enabled: capabilityEnabled,
    data,
    // A workspace switch is a loading state too: the old projection is withdrawn and the new
    // one is not asked for until the switch commits, and a gate must not read that as "off".
    isLoading: isSwitching || (enabled && query.isPending),
    error: query.error,
    refresh: query.refetch,
    writeUnavailableReason: query.error
      ? 'Write availability could not be verified. Existing study records remain readable.'
      : enabled && query.isPending
        ? 'Checking write availability…'
        : 'Planning changes are unavailable in this workspace.',
  };
}
