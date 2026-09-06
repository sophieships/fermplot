'use client';

import { useMemo } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Skeleton } from '@/components/ui/skeleton';
import { ArtifactEvidence } from '@/features/artifacts/components/artifact-evidence';
import { isAPIError } from '@/lib/api/errors';
import { useChartTheme } from '@/lib/chart-theme';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import {
  type ArtifactMaterializationRead,
  RENDERER_PROFILE,
} from '@/lib/validation/artifacts.schema';

export interface MaterializationResult {
  data: ArtifactMaterializationRead | undefined;
  isPending: boolean;
  error: unknown;
}

export const ITEM_CHART_HEIGHT = 260;

/**
 * One board item's evidence, drawn from the artifact graph through the same pure
 * renderer the artifact pages use. The board stores no payload of its own.
 */
export function BoardItemEvidence({
  result,
  title,
  width,
}: {
  result: MaterializationResult;
  title: string;
  width: number;
}) {
  const theme = useChartTheme();
  const materialization = result.data;
  const rendered = useMemo(() => {
    if (!materialization) return null;
    return renderStoredPayload(
      materialization.payload,
      title,
      { width, height: ITEM_CHART_HEIGHT, theme, locale: 'en-US', profile: RENDERER_PROFILE },
      materialization.renderer_profile
    );
  }, [materialization, theme, title, width]);

  if (result.isPending) return <Skeleton className="h-40 w-full" />;

  if (result.error || !materialization) {
    const missing = isAPIError(result.error) && result.error.status === 404;
    return (
      <Alert variant="error">
        <AlertDescription>
          {missing
            ? 'The evidence this item shows is no longer visible in this workspace.'
            : 'The evidence this item shows could not be loaded.'}
        </AlertDescription>
      </Alert>
    );
  }

  if (!rendered?.supported) {
    return (
      <Alert variant="error">
        <AlertDescription>
          {rendered?.supported === false
            ? rendered.reason
            : 'This payload cannot be rendered by this build.'}{' '}
          It is retained exactly as saved; payload hash {materialization.payload_hash}.
        </AlertDescription>
      </Alert>
    );
  }

  return (
    <ArtifactEvidence
      rendering={rendered.rendering}
      chartWidth={width}
      locale="en-US"
      profile={RENDERER_PROFILE}
    />
  );
}
