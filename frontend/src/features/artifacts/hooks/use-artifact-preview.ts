'use client';

import { useCallback } from 'react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { useMatchingPreview } from '@/hooks/use-matching-preview';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { useChartTheme } from '@/lib/chart-theme';
import {
  type ArtifactRendering,
  DEFAULT_RENDER_TIME_ZONE,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import { type ArtifactSpec, RENDERER_PROFILE } from '@/lib/validation/artifacts.schema';
import { refusalMessage } from '../lib/artifact-refusals';

export const PREVIEW_RENDER: EvidenceRenderOptions = {
  width: 640,
  height: PANEL_CHART_HEIGHT_PX,
  locale: 'en-US',
  timeZone: DEFAULT_RENDER_TIME_ZONE,
  profile: RENDERER_PROFILE,
};

type ArtifactPreview =
  | { rendering: ArtifactRendering; reason: null }
  | { rendering: null; reason: string };

type PreviewOutcome = { preview: ArtifactPreview; error: null } | { preview: null; error: string };

/**
 * Prepares one specification without saving it and renders the payload that comes back. The
 * preview is shown only while `current` is the specification it was prepared from.
 */
export function useArtifactPreview(current: ArtifactSpec | null) {
  const theme = useChartTheme();

  const prepare = useCallback(
    async (spec: ArtifactSpec, signal: AbortSignal): Promise<PreviewOutcome> => {
      try {
        const read = await artifactsAPI.preview(spec, { signal });
        const result = renderStoredPayload(
          read.payload,
          spec.title,
          { ...PREVIEW_RENDER, theme },
          read.renderer_build,
          true
        );
        return {
          preview: result.supported
            ? { rendering: result.rendering, reason: null }
            : { rendering: null, reason: result.reason },
          error: null,
        };
      } catch (failure) {
        return {
          preview: null,
          error:
            refusalMessage(
              failure,
              'This definition was refused: nothing was prepared. Check the selection and its budgets.'
            ) ?? 'The preview could not be prepared. Nothing was saved.',
        };
      }
    },
    [theme]
  );

  const { result, busy, run } = useMatchingPreview(current, prepare);

  return { preview: result?.preview ?? null, error: result?.error ?? null, busy, run };
}
