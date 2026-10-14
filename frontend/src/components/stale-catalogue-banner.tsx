'use client';

import { IconAlertTriangle, IconExternalLink } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useId } from 'react';
import { Alert, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { catalogueStatusAPI } from '@/lib/api/endpoints/catalogue-status';
import { useCurrentUser } from '@/providers/auth-provider';

export function StaleCatalogueBanner(): React.ReactElement | null {
  const { principal, scopeKey, isLoading, isSwitching, error, isWorkspaceReady } = useCurrentUser();
  const titleId = useId();
  const workspaceId = principal?.active_workspace?.id ?? null;
  const ready = !isLoading && !isSwitching && !error && isWorkspaceReady && workspaceId !== null;
  const status = useQuery({
    queryKey: ['catalogue-status', scopeKey, workspaceId],
    queryFn: ({ signal }) => catalogueStatusAPI.get({ signal, workspaceId }),
    enabled: ready,
    retry: false,
  });
  if (!ready || status.data?.stale !== true) {
    return null;
  }
  return (
    <div className="px-4 pt-6 lg:px-6 2xl:px-8">
      <Alert
        variant="warning"
        aria-labelledby={titleId}
        className="flex flex-wrap items-center justify-between gap-3 p-3"
      >
        <AlertTitle id={titleId} className="flex items-center gap-2">
          <IconAlertTriangle aria-hidden="true" className="size-4 shrink-0" />
          Observations withheld: metric catalogue changed
        </AlertTitle>
        <Button variant="outline" size="sm" asChild>
          <a
            href="https://github.com/sophieships/fermplot-redesign/blob/main/docs/ops/scientific-readiness.md#reviewed-apply-and-optional-repair"
            target="_blank"
            rel="noreferrer"
          >
            Review and repair <IconExternalLink aria-hidden="true" />
          </a>
        </Button>
      </Alert>
    </div>
  );
}
