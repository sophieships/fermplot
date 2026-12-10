import { format } from 'echarts/core';
import { subPixelOptimize } from 'zrender/lib/graphic/helper/subPixelOptimize.js';

// 54, not the design's 34: a narrow range nices to six-glyph ticks (`0.0125`, `36.985`), and
// with `outerBoundsMode: 'none'` a narrower gutter cuts them to `0…` or clips them into a
// different number (`6.98`). Six 12px mono glyphs are 43.2px; zrender truncates at the
// allowance (gutter minus the 8px margin) minus 1px.
export const PANEL_Y_GUTTER_PX = 54;
export const PANEL_RIGHT_PX = 8;
export const PANEL_LABEL_SIZE_PX = 12;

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

interface Candidate extends EventLabelRequest {
  index: number;
  rank: number;
  side: 'right' | 'left';
  preferred: 'right' | 'left';
  width: number;
  /**
   * Set once a later-ranked label is being placed: it may still turn to the other side of its
   * rule, which keeps it beside the rule, but never slides. One already slid stays put.
   */
  settled?: { left: number } | 'beside';
  /** The nearest rules either side, which a slid label may not pass. */
  previousRulePx: number;
  nextRulePx: number;
}

function preferredSide(rulePx: number, width: number, plot: PlotSpan): 'right' | 'left' {
  const fraction = plot.right > plot.left ? (rulePx - plot.left) / (plot.right - plot.left) : 0;
  if (fraction > EVENT_LABEL_FLIP_FRACTION) return 'left';
  return rulePx + EVENT_LABEL_PAD_PX + width > plot.right ? 'left' : 'right';
}

function besideRule({ rulePx, side, width }: Candidate): number {
  return side === 'right' ? rulePx + EVENT_LABEL_PAD_PX : rulePx - EVENT_LABEL_PAD_PX - width;
}

/** Whether every leader runs under other labels no farther than the allowance. */
function leadersClear(labels: readonly Candidate[], lefts: readonly number[]): boolean {
  return labels.every((label, i) => {
    const near = label.side === 'right' ? lefts[i] : lefts[i] + label.width;
    const from = Math.min(label.rulePx, near);
    const to = Math.max(label.rulePx, near);
    return labels.every(
      (other, j) =>
        j === i ||
        Math.min(to, lefts[j] + other.width) - Math.max(from, lefts[j]) <= EVENT_LEADER_MAX_UNDER_PX
    );
  });
}

/**
 * Lefts for labels in rule order, each slid only away from its rule and never past the next
 * rule, so no leader crosses a rule or runs far under another label; null when they cannot
 * all fit on the line.
 */
function arrange(labels: readonly Candidate[], plot: PlotSpan): number[] | null {
  const bounds = labels.map((label) => {
    if (label.settled && label.settled !== 'beside') {
      return { low: label.settled.left, high: label.settled.left };
    }
    const beside = besideRule(label);
    const fixed = label.settled === 'beside';
    if (label.side === 'right') {
      const high = Math.min(
        plot.right - label.width,
        Math.max(beside, label.nextRulePx - EVENT_LABEL_PAD_PX)
      );
      return { low: beside, high: fixed ? Math.min(high, beside) : high };
    }
    const low = Math.max(
      plot.left,
      Math.min(beside, label.previousRulePx + EVENT_LABEL_PAD_PX - label.width)
    );
    return { low: fixed ? Math.max(low, beside) : low, high: beside };
  });

  const lowest: number[] = [];
  labels.forEach((_, i) => {
    const after = i === 0 ? Number.NEGATIVE_INFINITY : lowest[i - 1] + labels[i - 1].width;
    lowest.push(Math.max(bounds[i].low, after + EVENT_LABEL_GAP_PX));
  });
  const highest: number[] = new Array(labels.length);
  for (let i = labels.length - 1; i >= 0; i -= 1) {
    const before = i === labels.length - 1 ? Number.POSITIVE_INFINITY : highest[i + 1];
    highest[i] = Math.min(bounds[i].high, before - EVENT_LABEL_GAP_PX - labels[i].width);
  }
  if (labels.some((_, i) => lowest[i] > highest[i])) return null;
  const lefts = labels.map((label, i) => (label.side === 'right' ? lowest[i] : highest[i]));
  return leadersClear(labels, lefts) ? lefts : null;
}

function displacement(labels: readonly Candidate[], lefts: readonly number[]): number {
  return labels.reduce(
    (total, label, i) =>
      total +
      Math.abs(lefts[i] - besideRule(label)) +
      (label.side === label.preferred ? 0 : EVENT_LABEL_FLIP_COST_PX),
    0
  );
}

function flip(label: Candidate): Candidate {
  return { ...label, side: label.side === 'right' ? 'left' : 'right' };
}

/**
 * Horizontal labels on one line above the plot. A label sits beside its rule, on the right
 * unless it is near the plot's right edge. When a neighbour of the same rank is in the way, the
 * two face away from each other or the label slides along the line, whichever moves
 * the labels least, and a leader joins a slid label to its rule. Requests are placed in order,
 * a label never slides to make room for a lower-ranked one, and one that cannot fit is left out:
 * its rule is still drawn.
 */
export function layoutEventLabels(
  requests: readonly EventLabelRequest[],
  rulesPx: readonly number[],
  plot: PlotSpan,
  fontFamily: string
): PlacedEventLabel[] {
  const rules = rulesPx.filter(Number.isFinite).sort((left, right) => left - right);
  let kept: Candidate[] = [];
  let lefts: number[] = [];
  let keptCost = 0;

  requests.forEach((request, index) => {
    if (!(request.rulePx >= plot.left && request.rulePx <= plot.right)) return;
    const rank = request.rank ?? 0;
    kept = kept.map((label, i) => {
      if (label.rank >= rank || label.settled) return label;
      const slid = Math.abs(lefts[i] - besideRule(label)) > EVENT_LABEL_MOVED_PX;
      return { ...label, settled: slid ? { left: lefts[i] } : 'beside' };
    });
    const width = eventLabelWidthPx(request.text, fontFamily, request.strong);
    const preferred = preferredSide(request.rulePx, width, plot);
    const own: Candidate = {
      ...request,
      index,
      rank,
      side: preferred,
      preferred,
      width,
      previousRulePx: rules.findLast((px) => px < request.rulePx) ?? Number.NEGATIVE_INFINITY,
      nextRulePx: rules.find((px) => px > request.rulePx) ?? Number.POSITIVE_INFINITY,
    };
    const before = kept.findLastIndex((label) => label.rulePx <= request.rulePx);
    const turned = (from: number, to: number, side?: 'left' | 'right') =>
      kept.map((label, i) =>
        i < from || i > to || (label.settled && label.settled !== 'beside')
          ? label
          : side
            ? { ...label, side }
            : flip(label)
      );
    // Labels near the new one turned: a neighbour either way, or a run of neighbours turned
    // away from it, since a crowded line makes room only when several turn together. Built
    // one at a time, so the early exit below skips the rest; a run that reaches a label
    // already turned that way repeats the shorter run.
    function* others(): Generator<Candidate[]> {
      yield kept;
      for (const i of [before, before + 1]) if (i >= 0 && i < kept.length) yield turned(i, i);
      for (let i = before; i >= 0; i -= 1) {
        if (i < before && kept[i].side === 'left') continue;
        yield turned(i, before, 'left');
      }
      for (let i = before + 1; i < kept.length; i += 1) {
        if (i > before + 1 && kept[i].side === 'right') continue;
        yield turned(before + 1, i, 'right');
      }
    }

    let best: { labels: Candidate[]; lefts: number[]; cost: number } | null = null;
    for (const rest of others()) {
      for (const candidate of [own, flip(own)]) {
        const labels = [...rest, candidate].sort((left, right) => left.rulePx - right.rulePx);
        const arranged = arrange(labels, plot);
        if (!arranged) continue;
        const cost = displacement(labels, arranged);
        if (!best || cost < best.cost) best = { labels, lefts: arranged, cost };
      }
      // The new label fits beside its rule on its own side and nothing else moved.
      if (best && best.cost - keptCost < EVENT_LABEL_MOVED_PX) break;
    }
    if (!best) return;
    kept = best.labels;
    lefts = best.lefts;
    keptCost = best.cost;
  });

  return kept.map((label, i) => ({
    index: label.index,
    rulePx: label.rulePx,
    text: label.text,
    ...(label.strong ? { strong: true } : {}),
    side: label.side,
    left: lefts[i],
    right: lefts[i] + label.width,
    leader: Math.abs(lefts[i] - besideRule(label)) > EVENT_LABEL_MOVED_PX,
  }));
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
