import type { RunEventMarker } from './run-event-markers';

/**
 * Gutter left of the plot for the y tick labels.
 *
 * The design says 34, sized to its four example metrics — all of them with round ranges
 * and two-digit ticks. Real fermPlot data does not oblige: a controlled variable is a
 * *flat* series, and `scale: true` on a flat series gives ECharts a degenerate extent
 * which it nices into `36.98 / 37.00 / 37.02`. Five glyphs of mono at 12px do not fit in
 * 34px, and `containLabel: false` clips rather than shrinks — a temperature axis read
 * `6.98`, which is not a wrong layout, it is a wrong number.
 *
 * 44 fits five glyphs. Fixed rather than measured, because a gutter that varied per panel
 * would put each panel's `0 h` at a different screen x and the row would stop reading
 * across.
 */
export const PANEL_Y_GUTTER_PX = 44;
export const PANEL_RIGHT_PX = 8;
/** Tick, cursor-chip, and event-label type size, in px. */
export const PANEL_LABEL_SIZE_PX = 12;

/**
 * A vertical markLine runs bottom-to-top, so ECharts' vertical alignment names are its
 * horizontal label sides: `insideEndBottom` is right and `insideEndTop` is left.
 */
const EVENT_LABEL_RIGHT_OF_RULE = 'insideEndBottom';
const EVENT_LABEL_LEFT_OF_RULE = 'insideEndTop';
type EventLabelPosition = typeof EVENT_LABEL_LEFT_OF_RULE | typeof EVENT_LABEL_RIGHT_OF_RULE;

/**
 * How far into the domain a rule has to be before its label prefers the left side.
 *
 * The design flips when the rule is within 72px of the plot's right edge (`fp-panel.jsx`,
 * `right = x < pw - 72`): 72 of its 313px plot is 0.23, and a quarter is the round number
 * nearest it. Kept as a fraction even now that the width is known, so a rule keeps the
 * same side on every panel width and under `dataZoom`; the pixel bounds below are what
 * stop a label from leaving the plot, not this.
 */
const EVENT_LABEL_FLIP_FRACTION = 0.75;
/** Safety room around a label; markLine supplies no padding of its own. */
export const EVENT_LABEL_PAD_PX = 2;
/** Clear vertical air between labels stacked along one event rule. */
const EVENT_LABEL_GAP_PX = 4;
const EVENT_LABEL_BAND_WIDTH_PX = PANEL_LABEL_SIZE_PX + 2 * EVENT_LABEL_PAD_PX;
// The half pixel clears the 1px rule stroke after ECharts snaps it onto a device pixel.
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

/** Conservative text length for collision checks without browser text metrics. */
export function estimatedTextLengthPx(label: string): number {
  // 0.6em is an average glyph width and over-estimates narrow glyphs, the safe direction.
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

/** Place all event labels together, so neighbours can share both sides and then stack. */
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
