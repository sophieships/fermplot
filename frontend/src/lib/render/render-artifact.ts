import type { ResponseEffects } from '@/lib/api/endpoints/study-results';
import type { ArtifactPayload } from '@/lib/validation/artifacts.schema';
import {
  ArtifactPayloadSchema,
  type EffectsPreviewPayload,
  EffectsPreviewPayloadSchema,
  SUPPORTED_PAYLOAD_BUILDS,
} from '@/lib/validation/artifacts.schema';
import type { ArtifactRendering, RenderNotice, RenderOptions } from './artifact-rendering';
import { kpiContributorTable, kpiFacts, kpiNotices, kpiValue } from './kpi-rendering';
import { cautionStatus } from './render-status';
import { retainedPointTable, seriesCharts, seriesFacts, seriesNotices } from './series-rendering';
import {
  matrixCoverage,
  matrixExclusionTable,
  matrixFacts,
  matrixNotices,
  matrixTable,
} from './table-rendering';
import {
  treatmentComparisonFacts,
  treatmentComparisonNotices,
  treatmentComparisonTables,
} from './treatment-comparison-rendering';

export type RenderResult =
  | { supported: true; rendering: ArtifactRendering }
  | { supported: false; reason: string };

function narrativeNotices(citations: readonly { label: string | null }[]): RenderNotice[] {
  if (citations.length > 0) return [];
  return [
    {
      code: 'uncited_narrative',
      status: cautionStatus('Authored text'),
      message: 'This narrative cites no evidence; it is the author’s text, not a calculated fact.',
    },
  ];
}

/**
 * One rendering of one saved payload. Pure: it fetches nothing, reads no workspace or
 * browser state and calls no route, so the browser and the Node exporter draw the same
 * evidence from the same bytes.
 */
export function renderArtifact(
  payload: ArtifactPayload | EffectsPreviewPayload,
  title: string,
  options: RenderOptions
): ArtifactRendering {
  if (payload.kind === 'timeseries:v1') {
    const charts = seriesCharts(payload);
    return {
      kind: payload.kind,
      title,
      charts,
      tables: charts.map((chart) => retainedPointTable(payload, chart, options)),
      facts: seriesFacts(payload),
      notices: seriesNotices(payload),
      kpi: null,
      narrative: null,
    };
  }
  if (payload.kind === 'response_table:v1') {
    const coverage = matrixCoverage(payload.matrix);
    const tables = [matrixTable(payload)];
    const exclusions = matrixExclusionTable(payload.matrix);
    if (exclusions) tables.push(exclusions);
    return {
      kind: payload.kind,
      title,
      charts: [],
      tables,
      facts: matrixFacts(payload, coverage),
      notices: matrixNotices(payload, coverage),
      kpi: null,
      narrative: null,
    };
  }
  if (payload.kind === 'kpi:v1') {
    return {
      kind: payload.kind,
      title,
      charts: [],
      tables: [kpiContributorTable(payload)],
      facts: kpiFacts(payload),
      notices: kpiNotices(payload),
      kpi: kpiValue(payload),
      narrative: null,
    };
  }
  if (payload.kind === 'effects:v1') {
    return {
      kind: payload.kind,
      title,
      charts: [],
      tables: [],
      facts: [],
      notices: [],
      kpi: null,
      narrative: null,
      effects: payload.response as ResponseEffects,
    };
  }
  if (payload.kind === 'treatment_comparison:v1') {
    return {
      kind: payload.kind,
      title,
      charts: [],
      tables: treatmentComparisonTables(payload, options),
      facts: treatmentComparisonFacts(payload),
      notices: treatmentComparisonNotices(payload),
      kpi: null,
      narrative: null,
      treatmentComparison: payload,
    };
  }
  return {
    kind: payload.kind,
    title,
    charts: [],
    tables: [],
    facts: [{ label: 'Citations', value: String(payload.citations.length) }],
    notices: narrativeNotices(payload.citations),
    kpi: null,
    narrative: { blocks: payload.blocks, citations: payload.citations },
  };
}

/**
 * Validate a stored payload before rendering it. A payload the closed schemas refuse, or
 * one written under a payload build this client has no schema for, is the
 * `render_state=unsupported` case: it is reported, never reinterpreted. The renderer profile
 * it was captured for is no reason to refuse it — the same bytes are drawn on screen and for
 * publication.
 */
export function renderStoredPayload(
  stored: unknown,
  title: string,
  options: RenderOptions,
  build: string,
  preview = false
): RenderResult {
  if (!SUPPORTED_PAYLOAD_BUILDS.includes(build)) {
    return {
      supported: false,
      reason:
        'This evidence was saved by another version of fermPlot and cannot be displayed here.',
    };
  }
  const saved = ArtifactPayloadSchema.safeParse(stored);
  const parsed = preview && !saved.success ? EffectsPreviewPayloadSchema.safeParse(stored) : saved;
  if (!parsed.success) {
    return {
      supported: false,
      reason: 'This version of fermPlot cannot display this evidence.',
    };
  }
  return { supported: true, rendering: renderArtifact(parsed.data, title, options) };
}
