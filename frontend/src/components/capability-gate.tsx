'use client';

import type { ReactNode } from 'react';
import { PageContainer } from '@/components/page-container';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Skeleton } from '@/components/ui/skeleton';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { CapabilityName } from '@/lib/validation/capabilities.schema';

export const CAPABILITY_SURFACES: Record<CapabilityName, string> = {
  planning: 'Experiment planning',
  responses: 'Experiment responses',
  artifacts: 'Artifacts, boards and templates',
  reports: 'Reports',
  agent_access: 'Agent credentials',
  screening: 'Screening',
};

/** The page shown in place of a surface whose capability this workspace does not run. */
export function CapabilityUnavailable({
  capability,
}: {
  capability: CapabilityName;
}): React.ReactElement {
  return (
    <PageContainer>
      <Alert variant="warning" data-testid="capability-unavailable">
        <AlertTitle>
          {CAPABILITY_SURFACES[capability]} are not available in this workspace
        </AlertTitle>
        <AlertDescription>
          <p>
            An operator must switch the capability on before anything here can be read or saved.
          </p>
          <p className="font-mono text-xs">capability_unavailable · {capability}</p>
        </AlertDescription>
      </Alert>
    </PageContainer>
  );
}

/**
 * Renders its page only while `GET /api/capabilities` reports the capability enabled;
 * a deep link into a disabled surface lands on the same notice as the hidden navigation.
 */
export function CapabilityGate({
  capability,
  children,
}: {
  capability: CapabilityName;
  children: ReactNode;
}): React.ReactElement {
  const capabilities = useSessionCapabilities();
  if (capabilities.isLoading) {
    return (
      <PageContainer>
        <Skeleton className="h-64 w-full" />
      </PageContainer>
    );
  }
  if (capabilities.error || !capabilities.enabled(capability))
    return <CapabilityUnavailable capability={capability} />;
  return <>{children}</>;
}
