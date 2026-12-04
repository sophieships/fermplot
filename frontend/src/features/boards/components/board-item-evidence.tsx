'use client';

import { useMemo } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Skeleton } from '@/components/ui/skeleton';
import { ArtifactEvidence } from '@/features/artifacts/components/artifact-evidence';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import { isAPIError } from '@/lib/api/errors';
import { useChartTheme } from '@/lib/chart-theme';
import type { EvidenceRenderOptions } from '@/lib/render/artifact-rendering';
import { renderStoredPayload } from '@/lib/render/render-artifact';

export interface MaterializationResult {
  data: ArtifactMaterializationRead | undefined;
  isPending: boolean;
  error: unknown;
  refetch: () => void;
}

/**
 * One board item's evidence, drawn from the artifact graph through the same pure
 * renderer the artifact pages use. The board stores no payload of its own.
 */
export function BoardItemEvidence({
  result,
  title,
  render,
  reading = false,
}: {
  result: MaterializationResult;
  title: string;
  render: EvidenceRenderOptions;
  reading?: boolean;
}) {
  const theme = useChartTheme();
  const materialization = result.data;
  const rendered = useMemo(() => {
    if (!materialization) return null;
    return renderStoredPayload(
      materialization.payload,
      title,
      { ...render, theme },
      materialization.renderer_build
    );
  }, [materialization, render, theme, title]);

  if (result.isPending) return <Skeleton className="h-40 w-full" />;

  if (result.error || !materialization) {
    if (isAPIError(result.error) && result.error.status === 404) {
      return (
        <Alert variant="error">
          <AlertDescription>
            The evidence this item shows is no longer visible in this workspace.
          </AlertDescription>
        </Alert>
      );
    }
    return <LoadError error={result.error} onRetry={result.refetch} />;
  }

  if (!rendered?.supported) {
    return (
      <Alert variant="error">
        <AlertDescription>
          {rendered?.supported === false
            ? rendered.reason
            : 'This payload cannot be rendered by this build.'}{' '}
          It is retained exactly as saved.
        </AlertDescription>
      </Alert>
    );
  }

  return <ArtifactEvidence rendering={rendered.rendering} render={render} reading={reading} />;
}
