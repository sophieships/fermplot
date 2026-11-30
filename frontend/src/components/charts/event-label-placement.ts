import { format } from 'echarts/core';

// 54, not the design's 34: a narrow range nices to six-glyph ticks (`0.0125`, `36.985`), and
// with `outerBoundsMode: 'none'` a narrower gutter cuts them to `0…` or clips them into a
// different number (`6.98`). Six 12px mono glyphs are 43.2px; zrender truncates at the
// allowance (gutter minus the 8px margin) minus 1px.
export const PANEL_Y_GUTTER_PX = 54;
export const PANEL_RIGHT_PX = 8;
export const PANEL_LABEL_SIZE_PX = 12;

export const EVENT_LABEL_SIZE_PX = 11;
const EVENT_LABEL_ROW_PX = EVENT_LABEL_SIZE_PX + 2;
const EVENT_LABEL_ROWS = 2;
// Between the plot's top edge and the first row's baseline.
const EVENT_LABEL_LIFT_PX = 4;
/** The band above the plot the labels are drawn in. */
export const EVENT_LABEL_STRIP_PX = EVENT_LABEL_LIFT_PX + EVENT_LABEL_ROWS * EVENT_LABEL_ROW_PX;
export const EVENT_LABEL_PAD_PX = 3;
const EVENT_LABEL_GAP_PX = 6;
const EVENT_LABEL_FLIP_FRACTION = 0.75;

/** The plot's horizontal insets from the canvas edges, in px. */
export interface PlotInsets {
  left: number;
  right: number;
}

const PANEL_INSETS: PlotInsets = { left: PANEL_Y_GUTTER_PX, right: PANEL_RIGHT_PX };

export interface RunEventMarker {
  hours: number;
  label: string;
}

export interface EventLabelSlot {
  /** The label's side of its rule: `left` aligned text runs to the right of it. */
  align: 'left' | 'right';
  /** 0 is the row nearest the plot. */
  row: number;
}

export interface EventLabelPlacement extends RunEventMarker {
  /** Null when no slot is free: the rule is drawn without its label. */
  slot: EventLabelSlot | null;
}

/** The label's drawn width, from the text measurer ECharts lays its own text out with. */
export function eventLabelWidthPx(label: string, fontFamily: string): number {
  return format.getTextRect(label, `${EVENT_LABEL_SIZE_PX}px ${fontFamily}`).width;
}

/**
 * Horizontal labels in rows above the plot: each beside its rule, on the rule's left near
 * the right edge or when the right side is taken, and a row up when both sides are taken.
 * A label with no free slot inside the plot is left out, so no label covers another.
 */
export function placeEventLabels(
  rules: readonly RunEventMarker[],
  xDomain: readonly [number, number],
  plotWidthPx: number,
  fontFamily: string,
  insets: PlotInsets = PANEL_INSETS
): EventLabelPlacement[] {
  const [from, to] = xDomain;
  const span = to - from;
  const plotLeftPx = insets.left;
  const plotRightPx = plotWidthPx - insets.right;
  const taken: Array<{ row: number; left: number; right: number }> = [];

  return [...rules]
    .sort((left, right) => left.hours - right.hours)
    .map((rule) => {
      const fraction = span > 0 ? (rule.hours - from) / span : 0;
      const rulePx = plotLeftPx + fraction * (plotRightPx - plotLeftPx);
      const width = eventLabelWidthPx(rule.label, fontFamily);
      const preferred = fraction > EVENT_LABEL_FLIP_FRACTION ? 'right' : 'left';
      const sides = [preferred, preferred === 'left' ? 'right' : 'left'] as const;

      for (let row = 0; row < EVENT_LABEL_ROWS; row += 1) {
        for (const align of sides) {
          const left =
            align === 'left' ? rulePx + EVENT_LABEL_PAD_PX : rulePx - EVENT_LABEL_PAD_PX - width;
          const right = left + width;
          const free =
            left >= plotLeftPx &&
            right <= plotRightPx &&
            taken.every(
              (label) =>
                label.row !== row ||
                right + EVENT_LABEL_GAP_PX <= label.left ||
                label.right + EVENT_LABEL_GAP_PX <= left
            );
          if (!free) continue;
          taken.push({ row, left, right });
          return { ...rule, slot: { align, row } };
        }
      }
      return { ...rule, slot: null };
    });
}

/** The markLine label that draws a slot in the strip above the plot. */
export function eventLabelOption({ align, row }: EventLabelSlot) {
  return {
    position: 'end' as const,
    align,
    distance: [0, EVENT_LABEL_LIFT_PX + row * EVENT_LABEL_ROW_PX] as [number, number],
    padding:
      align === 'left'
        ? ([0, 0, 0, EVENT_LABEL_PAD_PX] as [number, number, number, number])
        : ([0, EVENT_LABEL_PAD_PX, 0, 0] as [number, number, number, number]),
  };
}
