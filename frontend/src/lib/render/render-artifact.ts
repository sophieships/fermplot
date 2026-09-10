import type { ArtifactPayload } from '@/lib/validation/artifacts.schema';
import { ArtifactPayloadSchema, SUPPORTED_PAYLOAD_BUILDS } from '@/lib/validation/artifacts.schema';
import type { ArtifactRendering, RenderNotice, RenderOptions } from './artifact-rendering';
import { kpiContributorTable, kpiFacts, kpiNotices, kpiValue } from './kpi-rendering';
import { matrixCoverage, matrixFacts, matrixNotices, matrixTable } from './table-rendering';
import { cautionStatus } from './render-status';
import {
  retainedPointTable,
  seriesCharts,
  seriesFacts,
  seriesNotices,
} from './series-rendering';

export type RenderResult =
  | { supported: true; rendering: ArtifactRendering }
  | { supported: false; reason: string };

/** How a stored payload was captured: the profile it was drawn for and the schema build
 *  it was written under. */
export interface PayloadCapture {
  profile: string;
  build: string;
}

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
  payload: ArtifactPayload,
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
    return {
      kind: payload.kind,
      title,
      charts: [],
      tables: [matrixTable(payload)],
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
  return {
    kind: payload.kind,
    title,
    charts: [],
    tables: [],
    facts: [
      { label: 'Narrative size', value: `${payload.narrative_bytes} bytes` },
      { label: 'Citations', value: String(payload.citations.length) },
    ],
    notices: narrativeNotices(payload.citations),
    kpi: null,
    narrative: {
      blocks: payload.blocks,
      citations: payload.citations,
      bytes: payload.narrative_bytes,
    },
  };
}

/**
 * Validate a stored payload before rendering it. A payload the closed schemas refuse, or
 * one written under a payload build this client has no schema for, is the
 * `render_state=unsupported` case: it is reported, never reinterpreted. The profile it was
 * captured for is a fact about the evidence, not a reason to refuse it — the same bytes are
 * drawn on screen and for publication.
 */
export function renderStoredPayload(
  stored: unknown,
  title: string,
  options: RenderOptions,
  capture: PayloadCapture
): RenderResult {
  if (!SUPPORTED_PAYLOAD_BUILDS.includes(capture.build)) {
    return {
      supported: false,
      reason: `This evidence was written under payload build ${capture.build}, which this client has no schema for.`,
    };
  }
  const parsed = ArtifactPayloadSchema.safeParse(stored);
  if (!parsed.success) {
    const first = parsed.error.issues[0];
    return {
      supported: false,
      reason: `This payload does not match any schema this build renders (${first.path.join('.') || 'root'}: ${first.message}).`,
    };
  }
  const rendering = renderArtifact(parsed.data, title, options);
  return {
    supported: true,
    rendering: {
      ...rendering,
      facts: [
        ...rendering.facts,
        {
          label: 'Renderer',
          value: `captured for ${capture.profile} as ${capture.build}, drawn by ${options.profile}`,
        },
      ],
    },
  };
}
