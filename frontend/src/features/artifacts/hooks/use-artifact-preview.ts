'use client';

import { useCallback, useState } from 'react';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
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

export type ArtifactPreview =
  | { rendering: ArtifactRendering; reason: null }
  | { rendering: null; reason: string };

/** Prepares one specification without saving it and renders the payload that comes back. */
export function useArtifactPreview() {
  const theme = useChartTheme();
  const [preview, setPreview] = useState<ArtifactPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = useCallback(
    async (spec: ArtifactSpec, title: string) => {
      setError(null);
      setBusy(true);
      try {
        const read = await artifactsAPI.preview(spec);
        const result = renderStoredPayload(
          read.payload,
          title,
          { ...PREVIEW_RENDER, theme },
          { profile: read.renderer_profile, build: read.renderer_build }
        );
        setPreview(
          result.supported
            ? { rendering: result.rendering, reason: null }
            : { rendering: null, reason: result.reason }
        );
      } catch (failure) {
        setPreview(null);
        setError(
          refusalMessage(
            failure,
            'This definition was refused: nothing was prepared. Check the selection and its budgets.'
          ) ?? 'The preview could not be prepared. Nothing was saved.'
        );
      } finally {
        setBusy(false);
      }
    },
    [theme]
  );

  const clear = useCallback(() => {
    setPreview(null);
    setError(null);
  }, []);

  return { preview, error, busy, run, clear };
}
