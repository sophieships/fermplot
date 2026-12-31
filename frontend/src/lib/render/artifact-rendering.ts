import type { FlaggedPoint } from '@/components/charts/flagged-markers';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type { ResponseEffects } from '@/lib/api/endpoints/study-results';
import type { ChartGapSpan } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import type {
  ArtifactKindName,
  NarrativeBlock,
  ResolvedCitation,
} from '@/lib/validation/artifacts.schema';
import type { SeriesFrame } from '@/lib/validation/series.schema';
import type { TreatmentComparisonPayload } from '@/lib/validation/treatment-comparison.schema';

/**
 * Everything the renderer is allowed to know. It receives a validated payload and this,
 * and nothing else: no workspace state, no browser storage, no route and no clock.
 */
export interface RenderOptions {
  width: number;
  height: number;
  theme: ChartTheme;
  locale: string;
  /** IANA zone every timestamp and clock axis label is rendered in. */
  timeZone: string;
  /** The renderer profile this rendering is produced for, e.g. `interactive-v1`. */
  profile: string;
}

/** The zone saved evidence is rendered in unless a caller names another. */
export const DEFAULT_RENDER_TIME_ZONE = 'UTC';

/** Canvas height for saved evidence, on the artifact page and on a board alike. */
export const EVIDENCE_CHART_HEIGHT_PX = 320;

/** What a view declares; the theme is read from the running document, never from a payload. */
export type EvidenceRenderOptions = Omit<RenderOptions, 'theme'>;

/** A status the reader must be able to act on with the colour channel removed. */
export interface RenderStatus {
  tone: 'neutral' | 'caution' | 'blocked';
  label: string;
  glyph: string;
  detail: string | null;
}

export interface RenderColumn {
  key: string;
  label: string;
  unit: string | null;
  numeric: boolean;
}

/**
 * `value` is the exact stored number and `text` is only its presentation: a consumer that
 * needs arithmetic reads `value`, so no total is ever recovered from a rounded string.
 */
export interface RenderCell {
  text: string;
  value: number | null;
  detail: string | null;
  status: RenderStatus | null;
  provenance?: RenderFact[];
  resultId?: string;
}

interface RenderRow {
  key: string;
  cells: RenderCell[];
}

export interface RenderTable {
  caption: string;
  columns: RenderColumn[];
  rows: RenderRow[];
}

export interface RenderFact {
  label: string;
  value: string;
}

export interface RenderNotice {
  code: string;
  status: RenderStatus;
  message: string;
}

export interface RenderChartSeries {
  seriesId: string;
  runId: string;
  name: string;
  slot: number;
  dash: number;
  condition: string | null;
  conditionKey?: string;
  points: [number, number | null][];
  gapSpans: ChartGapSpan[];
  flaggedPoints: FlaggedPoint[];
}

export interface RenderChart {
  key: string;
  metricName: string;
  /** The metric as it is headed on screen: its name carrying its unit exactly once. */
  metricLabel: string;
  unit: string | null;
  frame: SeriesFrame;
  anchorEventType: string | null;
  /** What the x axis measures, in words. */
  xAxisLabel: string;
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  clockOriginMs: number | null;
  series: RenderChartSeries[];
  eventBands: MetricPanelEventBand[];
  phaseBands: MetricPanelEventBand[];
}

export interface RenderKpi {
  value: number | null;
  text: string;
  runLabels: string[];
  unitSymbol: string | null;
  statistic: string;
  scope: string;
  status: RenderStatus;
  treatments?: {
    key: string;
    label: string;
    text: string;
    eligibleCount: number;
    runLabels: string[];
  }[];
}

interface RenderNarrative {
  blocks: NarrativeBlock[];
  citations: ResolvedCitation[];
}

export interface ArtifactRendering {
  kind: ArtifactKindName;
  title: string;
  charts: RenderChart[];
  tables: RenderTable[];
  facts: RenderFact[];
  notices: RenderNotice[];
  kpi: RenderKpi | null;
  narrative: RenderNarrative | null;
  effects?: ResponseEffects;
  /** Drawn by Compare's own charts and summary table; `tables` holds the inputs behind them. */
  treatmentComparison?: TreatmentComparisonPayload;
}
