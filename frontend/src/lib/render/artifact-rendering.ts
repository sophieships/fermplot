import type { ChartGapSpan } from '@/lib/chart-rules';
import type { ChartTheme } from '@/lib/chart-theme';
import type { FlaggedPoint } from '@/components/charts/flagged-markers';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import type { Quality } from '@/lib/validation/common.schema';
import type {
  ArtifactKindName,
  NarrativeBlock,
  ResolvedCitation,
} from '@/lib/validation/artifacts.schema';
import type { SeriesFrame } from '@/lib/validation/series.schema';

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
}

export interface RenderRow {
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
  points: [number, number | null][];
  gapSpans: ChartGapSpan[];
  flaggedPoints: FlaggedPoint[];
}

export interface RenderChart {
  key: string;
  metricName: string;
  unit: string | null;
  frame: SeriesFrame;
  anchorEventType: string | null;
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  clockOriginMs: number | null;
  series: RenderChartSeries[];
  eventBands: MetricPanelEventBand[];
  phaseBands: MetricPanelEventBand[];
  qualityFilter: Quality[];
}

export interface RenderKpi {
  value: number | null;
  text: string;
  unitSymbol: string | null;
  statistic: string;
  scope: string;
  status: RenderStatus;
}

export interface RenderNarrative {
  blocks: NarrativeBlock[];
  citations: ResolvedCitation[];
  bytes: number;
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
}
