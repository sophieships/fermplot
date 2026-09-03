import type { RunEventMarker } from './run-event-markers';

// 44, not the design's 34: a flat series nices to five-glyph ticks (`36.98`), and with
// `containLabel: false` a 34px gutter clips them into a different number (`6.98`).
export const PANEL_Y_GUTTER_PX = 44;
export const PANEL_RIGHT_PX = 8;
export const PANEL_LABEL_SIZE_PX = 12;

// A vertical markLine runs bottom-to-top, so ECharts' vertical alignment names are its
// horizontal label sides.
const EVENT_LABEL_RIGHT_OF_RULE = 'insideEndBottom';
const EVENT_LABEL_LEFT_OF_RULE = 'insideEndTop';
type EventLabelPosition = typeof EVENT_LABEL_LEFT_OF_RULE | typeof EVENT_LABEL_RIGHT_OF_RULE;

const EVENT_LABEL_FLIP_FRACTION = 0.75;
export const EVENT_LABEL_PAD_PX = 2;
const EVENT_LABEL_GAP_PX = 4;
const EVENT_LABEL_BAND_WIDTH_PX = PANEL_LABEL_SIZE_PX + 2 * EVENT_LABEL_PAD_PX;
// The half pixel clears the 1px rule stroke after ECharts snaps it to a device pixel.
const EVENT_LABEL_DISTANCE_PX = EVENT_LABEL_BAND_WIDTH_PX / 2 + 0.5;

export interface EventLabelPlacement extends RunEventMarker {
  position: EventLabelPosition;
  /** ECharts `[along rule, away from rule]` distance, in px. */
  distance: [number, number];
}

interface EventLabelBox {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export function estimatedTextLengthPx(label: string): number {
  return label.length * 0.6 * PANEL_LABEL_SIZE_PX;
}

function boxesIntersect(left: EventLabelBox, right: EventLabelBox): boolean {
  return (
    left.left < right.right &&
    right.left < left.right &&
    left.top < right.bottom &&
    right.top < left.bottom
  );
}

export function placeEventLabels(
  rules: readonly RunEventMarker[],
  xDomain: readonly [number, number],
  plotWidthPx: number
): EventLabelPlacement[] {
  const [from, to] = xDomain;
  const span = to - from;
  const plotRightPx = plotWidthPx - PANEL_RIGHT_PX;
  const plotSpanPx = plotRightPx - PANEL_Y_GUTTER_PX;
  const placed: Array<{ placement: EventLabelPlacement; box: EventLabelBox }> = [];

  for (const rule of [...rules].sort((left, right) => left.hours - right.hours)) {
    const fraction = span > 0 ? (rule.hours - from) / span : 0;
    const rulePx = PANEL_Y_GUTTER_PX + fraction * plotSpanPx;
    const preferred =
      span > 0 && fraction > EVENT_LABEL_FLIP_FRACTION
        ? EVENT_LABEL_LEFT_OF_RULE
        : EVENT_LABEL_RIGHT_OF_RULE;
    const other =
      preferred === EVENT_LABEL_RIGHT_OF_RULE
        ? EVENT_LABEL_LEFT_OF_RULE
        : EVENT_LABEL_RIGHT_OF_RULE;
    const candidate = (position: EventLabelPosition, top: number) => {
      const innerEdge =
        rulePx +
        (position === EVENT_LABEL_RIGHT_OF_RULE
          ? EVENT_LABEL_DISTANCE_PX
          : -EVENT_LABEL_DISTANCE_PX);
      const right =
        position === EVENT_LABEL_RIGHT_OF_RULE
          ? innerEdge + PANEL_LABEL_SIZE_PX + EVENT_LABEL_PAD_PX
          : innerEdge + EVENT_LABEL_PAD_PX;
      const box = {
        left: right - EVENT_LABEL_BAND_WIDTH_PX,
        right,
        top,
        bottom: top + estimatedTextLengthPx(rule.label),
      };
      return {
        placement: {
          ...rule,
          position,
          // The first distance component becomes positive SVG translate-y after rotation.
          distance: [EVENT_LABEL_DISTANCE_PX + top, EVENT_LABEL_DISTANCE_PX] as [number, number],
        },
        box,
      };
    };
    const stackedTop = (position: EventLabelPosition) => {
      const { box } = candidate(position, 0);
      return placed.reduce(
        (bottom, prior) =>
          box.left < prior.box.right && prior.box.left < box.right
            ? Math.max(bottom, prior.box.bottom + EVENT_LABEL_GAP_PX)
            : bottom,
        0
      );
    };
    const candidates = [
      candidate(preferred, 0),
      candidate(other, 0),
      candidate(preferred, stackedTop(preferred)),
      candidate(other, stackedTop(other)),
    ];
    const chosen = candidates.find(
      ({ box }) =>
        box.left >= PANEL_Y_GUTTER_PX &&
        box.right <= plotRightPx &&
        placed.every((prior) => !boxesIntersect(box, prior.box))
    );
    placed.push(chosen === undefined ? candidates[0] : chosen);
  }

  return placed.map(({ placement }) => placement);
}
