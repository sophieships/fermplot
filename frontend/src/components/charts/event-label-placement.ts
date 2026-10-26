import type { RunEventMarker } from './run-event-markers';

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
const EVENT_LABEL_GAP_PX = 2;
const EVENT_LABEL_FLIP_FRACTION = 0.75;

/** The plot's horizontal insets from the canvas edges, in px. */
export interface PlotInsets {
  left: number;
  right: number;
}

const PANEL_INSETS: PlotInsets = { left: PANEL_Y_GUTTER_PX, right: PANEL_RIGHT_PX };

export interface EventLabelPlacement extends RunEventMarker {
  /** The label's side of its rule: `left` aligned text runs to the right of it. */
  align: 'left' | 'right';
  /** 0 is the row nearest the plot. */
  row: number;
}

export function estimatedTextLengthPx(label: string): number {
  return label.length * 0.6 * EVENT_LABEL_SIZE_PX;
}

/**
 * Horizontal labels in rows above the plot: each beside its rule, flipped to the rule's
 * left near the right edge or when the right side is taken, and lifted a row when both
 * sides collide with a label already placed.
 */
export function placeEventLabels(
  rules: readonly RunEventMarker[],
  xDomain: readonly [number, number],
  plotWidthPx: number,
  insets: PlotInsets = PANEL_INSETS
): EventLabelPlacement[] {
  const [from, to] = xDomain;
  const span = to - from;
  const plotLeftPx = insets.left;
  const plotRightPx = plotWidthPx - insets.right;
  const placed: Array<{ placement: EventLabelPlacement; left: number; right: number }> = [];

  for (const rule of [...rules].sort((left, right) => left.hours - right.hours)) {
    const fraction = span > 0 ? (rule.hours - from) / span : 0;
    const rulePx = plotLeftPx + fraction * (plotRightPx - plotLeftPx);
    const width = estimatedTextLengthPx(rule.label);
    const preferred = fraction > EVENT_LABEL_FLIP_FRACTION ? 'right' : 'left';
    const other = preferred === 'left' ? 'right' : 'left';
    const candidate = (align: 'left' | 'right', row: number) => {
      const left = align === 'left' ? rulePx + EVENT_LABEL_PAD_PX : rulePx - EVENT_LABEL_PAD_PX - width;
      return { placement: { ...rule, align, row }, left, right: left + width };
    };
    const candidates = Array.from({ length: EVENT_LABEL_ROWS }, (_, row) => [
      candidate(preferred, row),
      candidate(other, row),
    ]).flat();
    const overlapPx = (entry: (typeof candidates)[number]) =>
      placed
        .filter((prior) => prior.placement.row === entry.placement.row)
        .reduce(
          (total, prior) =>
            total +
            Math.max(
              0,
              Math.min(entry.right, prior.right) -
                Math.max(entry.left, prior.left) +
                EVENT_LABEL_GAP_PX
            ),
          0
        );
    const inside = candidates.filter(
      (entry) => entry.left >= plotLeftPx && entry.right <= plotRightPx
    );
    // When every slot collides, the one that covers least of its neighbours.
    const chosen = (inside.length > 0 ? inside : candidates).reduce((best, entry) =>
      overlapPx(entry) < overlapPx(best) ? entry : best
    );
    placed.push(chosen);
  }

  return placed.map(({ placement }) => placement);
}

/** The per-rule markLine label that draws a placement in the strip above the plot. */
export function eventLabelOption({ align, row }: Pick<EventLabelPlacement, 'align' | 'row'>) {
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
