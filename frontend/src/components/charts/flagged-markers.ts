import type { ScatterSeriesOption } from 'echarts/charts';
import type { Censoring } from '@/lib/api/endpoints/samples';
import { CHART_ANIMATION } from '@/lib/chart-rules';
import type { Quality } from '@/lib/validation/common.schema';

/** A plotted point whose stored quality is not `good`. */
export interface FlaggedPoint {
  hours: number;
  value: number;
  quality?: Quality;
  flag?: string;
}

export const FLAGGED_MARKER_RADIUS_PX = 3.2;

export const ASSAY_GOOD_MARKER_PX = 10;
// A flagged assay result can share its time and value with a good one; at the curve size its
// ring would sit inside the good point's fill, which is the same colour.
const ASSAY_FLAGGED_MARKER_PX = 14;

/**
 * One marker per non-good quality. `bad` needs its own symbol, not only its own hover row:
 * the diagnostic view draws it beside `suspect` in the same slot colour
 * (`docs/contracts/run-data.md`, "Quality selection").
 */
export const FLAGGED_MARKER_SYMBOLS = [
  { quality: 'suspect', symbol: 'circle', label: 'suspect' },
  { quality: 'bad', symbol: 'diamond', label: 'invalidated' },
] as const satisfies readonly { quality: Quality; symbol: string; label: string }[];

/** Series id prefix: the legend is built by exclusion, and a marker is not a curve. */
export const FLAGGED_MARKER_SERIES_ID = '__fermplot_flagged__';

export type FlaggedMarkerSeries = ScatterSeriesOption & { id: string; name: string };

/** The marker series id for one quality label of the series `seriesId`. */
export function flaggedMarkerSeriesId(seriesId: string, label: string): string {
  return `${FLAGGED_MARKER_SERIES_ID}${seriesId} (${label})`;
}

/** A censored result's open triangle points the way its true value lies from the bound. */
export const CENSORED_MARKER_SYMBOLS = [
  { censoring: 'left', symbolRotate: 180, label: 'below bound' },
  { censoring: 'right', symbolRotate: 0, label: 'above bound' },
] as const satisfies readonly { censoring: Censoring; symbolRotate: number; label: string }[];

export interface CensoredPoint {
  hours: number;
  value: number;
  censoring?: Censoring;
}

function flaggedMarkers(
  id: string,
  name: string,
  data: readonly (readonly [number, number])[],
  color: string,
  symbol: string
): FlaggedMarkerSeries {
  return {
    id,
    name,
    type: 'scatter',
    data: data.map((point) => [point[0], point[1]]),
    symbol,
    symbolSize: FLAGGED_MARKER_RADIUS_PX * 2,
    animation: CHART_ANIMATION,
    // Out of the axis tooltip: the marker sits on a curve point the tooltip already prints,
    // and its own row would repeat the value under a suffixed name with no unit.
    tooltip: { show: false },
    itemStyle: { color: 'transparent', borderColor: color, borderWidth: 1.4 },
  };
}

/** Scatter series per flagged quality, in `FLAGGED_MARKER_SYMBOLS` order; empty ones are dropped. */
export function flaggedPointSeries(
  name: string,
  points: readonly FlaggedPoint[],
  color: string,
  seriesId: string = name
): FlaggedMarkerSeries[] {
  const markers = FLAGGED_MARKER_SYMBOLS.flatMap(({ quality, symbol, label }) => {
    const matching = points.filter((point) => point.quality === quality);
    if (matching.length === 0) return [];
    return [
      flaggedMarkers(
        flaggedMarkerSeriesId(seriesId, label),
        `${name} (${label})`,
        matching.map((point) => [point.hours, point.value] as const),
        color,
        symbol
      ),
    ];
  });
  const flagged = points.filter((point) => point.flag);
  if (flagged.length > 0) {
    markers.push(
      flaggedMarkers(
        flaggedMarkerSeriesId(seriesId, 'basis'),
        `${name} (basis)`,
        flagged.map((point) => [point.hours, point.value]),
        color,
        'triangle'
      )
    );
  }
  return markers;
}

/** `flaggedPointSeries` for assay results, ringed outside the larger good assay point. */
export function flaggedAssaySeries(
  name: string,
  points: readonly FlaggedPoint[],
  color: string,
  seriesId: string = name
): FlaggedMarkerSeries[] {
  return flaggedPointSeries(name, points, color, seriesId).map((entry) => ({
    ...entry,
    symbolSize: ASSAY_FLAGGED_MARKER_PX,
  }));
}

/** Open triangles for the censored points among `points`, one series per direction. */
export function censoredAssaySeries(
  name: string,
  points: readonly CensoredPoint[],
  color: string,
  seriesId: string = name
): FlaggedMarkerSeries[] {
  return CENSORED_MARKER_SYMBOLS.flatMap(({ censoring, symbolRotate, label }) => {
    const matching = points.filter((point) => point.censoring === censoring);
    if (matching.length === 0) return [];
    return [
      {
        ...flaggedMarkers(
          flaggedMarkerSeriesId(seriesId, label),
          `${name} (${label})`,
          matching.map((point) => [point.hours, point.value] as const),
          color,
          'triangle'
        ),
        symbolRotate,
        symbolSize: ASSAY_FLAGGED_MARKER_PX,
      },
    ];
  });
}
