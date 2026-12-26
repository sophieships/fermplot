import { format } from 'echarts/core';
import { subPixelOptimize } from 'zrender/lib/graphic/helper/subPixelOptimize.js';
import { formatTickValue } from '@/lib/format-measurement';
import { axisTicks, type NiceAxisExtent } from '@/lib/numeric-extent';

// 54, not the design's 34: a narrow range nices to six-glyph ticks (`0.0125`, `36.985`), and
// with `outerBoundsMode: 'none'` a narrower gutter cuts them to `0…` or clips them into a
// different number (`6.98`). Six 12px mono glyphs are 43.2px; zrender truncates at the
// allowance (gutter minus the 8px margin) minus 1px.
export const PANEL_Y_GUTTER_PX = 54;
export const PANEL_RIGHT_PX = 8;
export const PANEL_LABEL_SIZE_PX = 12;
export const AXIS_LABEL_MARGIN_PX = 8;
const TICK_GLYPH_PX = 0.6 * PANEL_LABEL_SIZE_PX;

/** The gutter that prints every tick of `extent` whole, never narrower than `minimum`. */
export function tickGutterPx(extent: NiceAxisExtent | null, minimum: number): number {
  if (!extent) return minimum;
  const glyphs = Math.max(...axisTicks(extent).map((tick) => formatTickValue(tick).length));
  return Math.max(minimum, Math.ceil(glyphs * TICK_GLYPH_PX) + AXIS_LABEL_MARGIN_PX + 1);
}

export const EVENT_LABEL_SIZE_PX = 11;
const EVENT_LABEL_LINE_PX = EVENT_LABEL_SIZE_PX + 2;
// Between the plot's top edge and the labels' baseline: the leader of a moved label runs here.
const EVENT_LABEL_LIFT_PX = 6;
const EVENT_LEADER_CLEARANCE_PX = 1;
/** The band above the plot the labels are drawn in. */
export const EVENT_LABEL_STRIP_PX = EVENT_LABEL_LIFT_PX + EVENT_LABEL_LINE_PX;
const EVENT_LABEL_PAD_PX = 3;
const EVENT_LABEL_GAP_PX = 6;
const EVENT_LABEL_FLIP_FRACTION = 0.75;
const EVENT_LABEL_MOVED_PX = 0.5;
// What putting a label on the far side of its rule counts as, in px slid, when two
// arrangements are compared.
const EVENT_LABEL_FLIP_COST_PX = 4;
// A leader may pass under the end of the label beside it, about one short word, and no
// farther: past that it reads as that label's underline, so the label is left out instead.
const EVENT_LEADER_MAX_UNDER_PX = 24;
const EVENT_LABEL_STRONG_WEIGHT = 600;

export interface RunEventMarker {
  hours: number;
  label: string;
  /** The event's catalogue code; absent on a phase start and on an event read without one. */
  kind?: string;
}

const INCIDENT_KINDS: ReadonlySet<string> = new Set([
  'antifoam_addition',
  'foam_out',
  'utility_upset',
  'probe_calibration',
]);

/** An incident is drawn as a mark the hover card names, never as a labelled rule. */
export function isIncident(marker: Pick<RunEventMarker, 'kind'>): boolean {
  return marker.kind !== undefined && INCIDENT_KINDS.has(marker.kind);
}

/** Contamination makes every reading after it suspect: it is labelled first, in a heavier weight. */
export function isFault(marker: Pick<RunEventMarker, 'kind'>): boolean {
  return marker.kind === 'contamination_detected';
}

/** A source label the catalogue does not know: drawn as a ring the hover card names. */
export function isUnrecognised(marker: Pick<RunEventMarker, 'kind'>): boolean {
  return marker.kind === 'unassigned';
}

/**
 * A rule promises a name above it, so only the events that claim the label line get one. The
 * others are marks at the top of the plot.
 */
export function drawsRule(marker: Pick<RunEventMarker, 'kind'>): boolean {
  return !isIncident(marker) && !isUnrecognised(marker);
}

const RUN_END_KINDS: ReadonlySet<string> = new Set(['inoculation', 'final_harvest']);

/**
 * Lower claims the label line first: contamination, then the process milestones, then the
 * run's two ends, which the start and end of the data already show.
 */
export function labelRank(marker: Pick<RunEventMarker, 'kind'>): number {
  if (isFault(marker)) return 0;
  if (marker.kind !== undefined && RUN_END_KINDS.has(marker.kind)) return 2;
  return 1;
}

/** Labels in the order they claim space: by `labelRank`, then by time. */
export function byLabelPriority(markers: readonly RunEventMarker[]): RunEventMarker[] {
  return [...markers].sort(
    (left, right) => labelRank(left) - labelRank(right) || left.hours - right.hours
  );
}

/** The plot's horizontal extent on the canvas, in px. */
export interface PlotSpan {
  left: number;
  right: number;
}

export interface EventLabelRequest {
  rulePx: number;
  text: string;
  /** From `labelRank`; requests come in rank order, and a label never slides for a later rank. */
  rank?: number;
  /** Set in the heavier weight. */
  strong?: boolean;
}

export interface PlacedEventLabel extends EventLabelRequest {
  /** The request's index. */
  index: number;
  /** The side of the rule the text is on. */
  side: 'right' | 'left';
  left: number;
  right: number;
  /** Set when the label was slid away from its rule: the leader joins the two. */
  leader: boolean;
}

/** The weight a label is drawn in. */
export function eventLabelWeight(strong: boolean | undefined): number | 'normal' {
  return strong ? EVENT_LABEL_STRONG_WEIGHT : 'normal';
}

/** The label's drawn width, from the text measurer ECharts lays its own text out with. */
export function eventLabelWidthPx(label: string, fontFamily: string, strong = false): number {
  const weight = strong ? `${EVENT_LABEL_STRONG_WEIGHT} ` : '';
  return format.getTextRect(label, `${weight}${EVENT_LABEL_SIZE_PX}px ${fontFamily}`).width;
}

/**
 * Events at the same hour are one rule with one label naming them all. It ranks as its
 * best-ranked event.
 */
export function mergeCoincidentMarkers(markers: readonly RunEventMarker[]): RunEventMarker[] {
  const byHour = new Map<number, { labels: string[]; best: RunEventMarker }>();
  for (const marker of [...markers].sort((left, right) => left.hours - right.hours)) {
    const merged = byHour.get(marker.hours);
    if (!merged) byHour.set(marker.hours, { labels: [marker.label], best: marker });
    else {
      if (!merged.labels.includes(marker.label)) merged.labels.push(marker.label);
      if (labelRank(marker) < labelRank(merged.best)) merged.best = marker;
    }
  }
  return [...byHour].map(([hours, { labels, best }]) => ({
    hours,
    label: labels.join(' · '),
    ...(best.kind === undefined ? {} : { kind: best.kind }),
  }));
}

/**
 * The event the time axis counts from: one event type at hour 0, not an incident. An event
 * with a rule there comes before one drawn as a ring. The axis title names it, so it draws no
 * rule or mark: one would sit on the y axis and say the title again.
 */
export function axisOriginLabel(markers: readonly RunEventMarker[]): string | null {
  const atZero = markers.filter((marker) => marker.hours === 0 && !isIncident(marker));
  const ruled = atZero.filter(drawsRule);
  const labels = new Set((ruled.length > 0 ? ruled : atZero).map((marker) => marker.label));
  return labels.size === 1 ? [...labels][0] : null;
}

export function hoursFromAxisName(originLabel: string): string {
  return `Hours from ${originLabel.toLowerCase()}`;
}

type Side = PlacedEventLabel['side'];

interface Candidate extends EventLabelRequest {
  index: number;
  width: number;
  preferred: Side;
  leftBeside: number;
  rightBeside: number;
  leftSlideLimit: number;
  rightSlideLimit: number;
  settled?: PlacedEventLabel;
}

function preferredSide(rulePx: number, width: number, plot: PlotSpan): Side {
  const fraction = plot.right > plot.left ? (rulePx - plot.left) / (plot.right - plot.left) : 0;
  if (fraction > EVENT_LABEL_FLIP_FRACTION) return 'left';
  return rulePx + EVENT_LABEL_PAD_PX + width > plot.right ? 'left' : 'right';
}

interface Layout {
  right: number;
  wideRight: number;
  wideLeftLimit: number;
  count: number;
  cost: number;
  order: number;
  last?: { label: PlacedEventLabel; previous: Layout };
}

const EMPTY_LAYOUT: Layout = {
  right: -Infinity,
  wideRight: -Infinity,
  wideLeftLimit: -Infinity,
  count: 0,
  cost: 0,
  order: 0,
};
const PX_EPSILON = 1e-9;

function leftPositions(labels: readonly Candidate[]): number[][] {
  const positions: number[][] = new Array(labels.length);
  for (let i = labels.length - 1; i >= 0; i -= 1) {
    const { leftBeside, leftSlideLimit, width, settled } = labels[i];
    if (settled?.leader) {
      positions[i] = settled.side === 'left' ? [settled.left] : [];
      continue;
    }
    if (leftBeside < leftSlideLimit) {
      positions[i] = [];
      continue;
    }
    const lefts = new Set([leftBeside]);
    // Only another left-facing label can force a slide. Opposite sides already clear by two pads.
    if (!settled && leftSlideLimit < leftBeside) {
      for (let j = i + 1; j < labels.length; j += 1) {
        for (const nextLeft of positions[j]) {
          const left = nextLeft - EVENT_LABEL_GAP_PX - width;
          if (left >= leftSlideLimit - PX_EPSILON && left < leftBeside) {
            lefts.add(Math.max(leftSlideLimit, left));
          }
        }
      }
    }
    positions[i] = [...lefts];
  }
  return positions;
}

function addLabel(layout: Layout, candidate: Candidate, side: Side, left: number): Layout | null {
  const { index, rulePx, text, strong, width, preferred, leftBeside, rightBeside } = candidate;
  const wide = width > EVENT_LEADER_MAX_UNDER_PX;
  if (
    left + PX_EPSILON < layout.right + EVENT_LABEL_GAP_PX ||
    (wide && left + PX_EPSILON < layout.wideLeftLimit) ||
    (side === 'right' && layout.wideRight > rulePx + EVENT_LEADER_MAX_UNDER_PX + PX_EPSILON)
  ) {
    return null;
  }
  const slide = Math.abs(left - (side === 'left' ? leftBeside : rightBeside));
  const right = left + width;
  const label: PlacedEventLabel = {
    index,
    rulePx,
    text,
    ...(strong ? { strong: true } : {}),
    side,
    left,
    right,
    leader: slide > EVENT_LABEL_MOVED_PX,
  };
  return {
    right,
    // Earlier wide labels already clear this rule, and therefore clear every later rule.
    wideRight: side === 'right' && wide ? right : -Infinity,
    wideLeftLimit: side === 'left' ? rulePx - EVENT_LEADER_MAX_UNDER_PX : -Infinity,
    count: layout.count + 1,
    cost: layout.cost + slide + (side === preferred ? 0 : EVENT_LABEL_FLIP_COST_PX),
    order: layout.order + index,
    last: { label, previous: layout },
  };
}

function prune(layouts: Layout[], nextRule: number, nextLeft: number): Layout[] {
  layouts.sort(
    (a, b) =>
      b.count - a.count ||
      a.cost - b.cost ||
      a.order - b.order ||
      a.right - b.right ||
      a.wideRight - b.wideRight ||
      a.wideLeftLimit - b.wideLeftLimit
  );
  const best: Layout[] = [];
  for (const layout of layouts) {
    // Edges that clear every remaining label or leader impose the same constraint.
    const rightLimit = Math.max(layout.right, nextLeft - EVENT_LABEL_GAP_PX);
    const wideRightLimit = Math.max(layout.wideRight, nextRule + EVENT_LEADER_MAX_UNDER_PX);
    const wideLeftLimit = Math.max(layout.wideLeftLimit, rightLimit + EVENT_LABEL_GAP_PX);
    if (
      best.some(
        (other) =>
          other.right <= rightLimit &&
          other.wideRight <= wideRightLimit &&
          other.wideLeftLimit <= wideLeftLimit
      )
    ) {
      continue;
    }
    best.push(layout);
  }
  return best;
}

function searchRank(labels: readonly Candidate[]): Map<number, PlacedEventLabel> | null {
  const lefts = leftPositions(labels);
  const minLefts: number[] = new Array(labels.length + 1);
  minLefts[labels.length] = Infinity;
  for (let i = labels.length - 1; i >= 0; i -= 1) {
    minLefts[i] = Math.min(minLefts[i + 1], labels[i].rightBeside);
    for (const left of lefts[i]) minLefts[i] = Math.min(minLefts[i], left);
  }
  let layouts = [EMPTY_LAYOUT];
  labels.forEach((label, i) => {
    const { rightBeside, rightSlideLimit, settled } = label;
    const maxLeft = settled ? Math.min(rightBeside, rightSlideLimit) : rightSlideLimit;
    const next = settled ? [] : [...layouts];
    for (const left of lefts[i]) {
      for (const layout of layouts) {
        const placed = addLabel(layout, label, 'left', left);
        if (!placed) continue;
        next.push(placed);
        break;
      }
    }
    if (!settled?.leader || settled.side === 'right') {
      let bestLeft = Infinity;
      for (const layout of layouts) {
        const left = settled?.leader
          ? settled.left
          : Math.max(rightBeside, layout.right + EVENT_LABEL_GAP_PX);
        if (left >= bestLeft || (!settled?.leader && left > maxLeft)) continue;
        const placed = addLabel(layout, label, 'right', left);
        if (!placed) continue;
        next.push(placed);
        if (left === rightBeside || settled) break;
        bestLeft = left;
      }
    }
    layouts = prune(next, labels[i + 1]?.rulePx ?? Infinity, minLefts[i + 1]);
  });
  if (!layouts.length) return null;
  const placed: PlacedEventLabel[] = [];
  for (let last = layouts[0].last; last; last = last.previous.last) placed.push(last.label);
  return new Map(placed.reverse().map((label) => [label.index, label]));
}

/**
 * Labels claim space by rank. Within a rank, keep the most labels at the least cost.
 * Later ranks can turn a label beside its rule, while a label with a leader stays put.
 */
export function layoutEventLabels(
  requests: readonly EventLabelRequest[],
  rulesPx: readonly number[],
  plot: PlotSpan,
  fontFamily: string
): PlacedEventLabel[] {
  const rules = rulesPx.filter(Number.isFinite).sort((left, right) => left - right);
  const labels = requests
    .flatMap((request, index): Candidate[] => {
      const { rulePx, text, strong } = request;
      if (!(rulePx >= plot.left && rulePx <= plot.right)) return [];
      const width = eventLabelWidthPx(text, fontFamily, strong);
      const leftBeside = rulePx - EVENT_LABEL_PAD_PX - width;
      const rightBeside = rulePx + EVENT_LABEL_PAD_PX;
      const previous = rules.findLast((px) => px < rulePx) ?? -Infinity;
      const next = rules.find((px) => px > rulePx) ?? Infinity;
      return [
        {
          ...request,
          index,
          width,
          preferred: preferredSide(rulePx, width, plot),
          leftBeside,
          rightBeside,
          leftSlideLimit: Math.max(
            plot.left,
            Math.min(leftBeside, previous + EVENT_LABEL_PAD_PX - width)
          ),
          rightSlideLimit: Math.min(
            plot.right - width,
            Math.max(rightBeside, next - EVENT_LABEL_PAD_PX)
          ),
        },
      ];
    })
    .sort((a, b) => a.rulePx - b.rulePx);
  const ranks = [...new Set(labels.map(({ rank }) => rank ?? 0))].sort((a, b) => a - b);
  let kept = new Map<number, PlacedEventLabel>();
  for (const rank of ranks) {
    const candidates = labels.flatMap((label) => {
      if ((label.rank ?? 0) === rank) return [label];
      const settled = kept.get(label.index);
      return settled ? [{ ...label, settled }] : [];
    });
    kept = searchRank(candidates) ?? kept;
  }
  return [...kept.values()];
}

export interface EventLabelDrawing {
  textLeft: number;
  textBottom: number;
  /** The leader's points from the top of the rule to the text, or null beside the rule. */
  leader: [number, number][] | null;
}

export function eventLabelDrawing(label: PlacedEventLabel, plotTopPx: number): EventLabelDrawing {
  const textBottom = plotTopPx - EVENT_LABEL_LIFT_PX;
  const end = label.side === 'right' ? label.left : label.right;
  return {
    textLeft: label.left,
    textBottom,
    leader: label.leader
      ? [
          // Where ECharts draws the 1px rule: snapped to the half pixel.
          [subPixelOptimize(label.rulePx, 1, true), plotTopPx],
          [end, textBottom + EVENT_LEADER_CLEARANCE_PX],
        ]
      : null,
  };
}
