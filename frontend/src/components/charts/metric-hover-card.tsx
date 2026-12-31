import { Fragment, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LineSample } from '@/components/charts/line-sample';
import {
  clockLabel,
  type RunTimeAxisMode,
  zonedClockLabel,
} from '@/components/charts/metric-panel-option';
import type { Censoring } from '@/lib/api/endpoints/samples';
import { formatAssayValue, formatElapsedHours } from '@/lib/format-measurement';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';

export interface MetricHoverRow {
  code: string;
  name: string;
  unit: string | null;
  value: number | null;
  /** `value` as the row prints it, when four figures would contradict its `pointNote`. */
  valueText?: string;
  observationHours: number | null;
  nearby: boolean;
  slot: number;
  dash?: number;
  /** The condition the row's run belongs to; consecutive rows of one condition share a heading. */
  group?: string;
  quality?: Quality;
  pointNote?: string | null;
  censoring?: Censoring;
  /** An assay result's value and unit as reported, when `value` is a converted one. */
  reported?: { value: number; unit: string | null };
  /** The sample a matched assay point was measured on. */
  observation?: string;
}

interface MetricHoverCardProps {
  hours: number;
  clockOriginMs: number | null;
  rows: readonly MetricHoverRow[];
  slotColor: (slot: number) => string;
  anchor: HoverCardAnchor;
  xMode?: RunTimeAxisMode;
  subtitle?: React.ReactNode;
  /** The events drawn at the pointer, by name. */
  events?: readonly string[];
  showRowUnits?: boolean;
  widthPx?: number;
}

/** The pointer in viewport pixels, and the column the card should stay inside when it fits. */
export interface HoverCardAnchor {
  keyboard?: boolean;
  x: number;
  y: number;
  column?: { left: number; right: number };
}

interface Box {
  width: number;
  height: number;
}

const HOVER_CARD_WIDTH_PX = 304;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;
// Past this many rows each row drops its detail line, so twelve runs fit a phone screen.
const COMPACT_ROW_COUNT = 8;

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), Math.max(max, min));
}

/**
 * Where the card goes: beside the pointer inside its column, else anywhere on screen, and
 * below the pointer, else above it, else shifted up until it fits the viewport.
 */
export function hoverCardPlacement(
  anchor: HoverCardAnchor,
  card: Box,
  viewport: Box
): { left: number; top: number } {
  const screenLeft = HOVER_CARD_MARGIN_PX;
  const screenRight = viewport.width - HOVER_CARD_MARGIN_PX;
  const columnLeft = Math.max(anchor.column?.left ?? screenLeft, screenLeft);
  const columnRight = Math.min(anchor.column?.right ?? screenRight, screenRight);
  const [minLeft, maxRight] =
    columnRight - columnLeft >= card.width ? [columnLeft, columnRight] : [screenLeft, screenRight];
  const right = anchor.x + HOVER_CARD_OFFSET_PX;
  const leftOf = anchor.x - HOVER_CARD_OFFSET_PX - card.width;
  const left =
    right + card.width <= maxRight
      ? right
      : leftOf >= minLeft
        ? leftOf
        : clamp(right, minLeft, maxRight - card.width);

  const below = anchor.y + HOVER_CARD_OFFSET_PX;
  const above = anchor.y - HOVER_CARD_OFFSET_PX - card.height;
  const bottom = viewport.height - HOVER_CARD_MARGIN_PX;
  const top =
    below + card.height <= bottom
      ? below
      : above >= HOVER_CARD_MARGIN_PX
        ? above
        : clamp(bottom - card.height, HOVER_CARD_MARGIN_PX, bottom);
  return { left, top };
}

// One grid for every row, not one per row: separate grids size their value track from their
// own row, and the values then step in and out instead of forming a column.
const HOVER_CARD_COLUMNS = '16px minmax(0, 1fr) auto 14px';

// One card for the grid: every panel's ECharts tooltip is off (`showContent: false`).
// `pointer-events-none`: it sits over the panels it describes. Portalled and fixed: a
// container-query ancestor is the containing block for `fixed`, and an absolute card ran past
// the bottom of the window.
export function MetricHoverCard({
  hours,
  clockOriginMs,
  rows,
  slotColor,
  anchor,
  xMode = 'relative',
  subtitle,
  events = [],
  showRowUnits = true,
  widthPx = HOVER_CARD_WIDTH_PX,
}: MetricHoverCardProps) {
  const cardRef = useRef<HTMLDivElement>(null);
  const [placed, setPlaced] = useState<{ left: number; top: number } | null>(null);
  const compact = rows.length > COMPACT_ROW_COUNT;
  useLayoutEffect(() => {
    const card = cardRef.current;
    if (!card) return;
    const next = hoverCardPlacement(
      anchor,
      { width: card.offsetWidth, height: card.offsetHeight },
      { width: window.innerWidth, height: window.innerHeight }
    );
    setPlaced((current) =>
      current && current.left === next.left && current.top === next.top ? current : next
    );
  }, [anchor, rows, widthPx]);
  const timeLabel = (at: number) =>
    xMode === 'clock' && clockOriginMs !== null
      ? clockLabel(at, clockOriginMs)
      : formatElapsedHours(at);
  const flagged = rows.filter(
    (row): row is MetricHoverRow & { quality: Exclude<Quality, 'good'> } =>
      row.nearby && row.quality !== undefined && row.quality !== 'good'
  );

  return createPortal(
    <div
      ref={cardRef}
      role="tooltip"
      aria-live={anchor.keyboard ? 'polite' : undefined}
      data-testid="metric-hover-card"
      // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
      className="pointer-events-none fixed z-50 rounded-md border bg-popover px-2.25 pt-1.75 pb-2 shadow-[0_1px_3px_color-mix(in_srgb,var(--foreground)_12%,transparent)]"
      style={{
        left: placed?.left ?? 0,
        top: placed?.top ?? 0,
        width: `min(${widthPx}px, calc(100vw - ${2 * HOVER_CARD_MARGIN_PX}px))`,
        visibility: placed ? 'visible' : 'hidden',
      }}
    >
      <div className="flex items-baseline justify-between gap-2 border-b pb-1.25">
        <span className="font-mono text-mono font-medium tabular-nums whitespace-nowrap">
          {xMode === 'clock' && clockOriginMs !== null
            ? zonedClockLabel(hours, clockOriginMs)
            : formatElapsedHours(hours)}
        </span>
        {xMode === 'relative' && clockOriginMs !== null && (
          <span className="font-mono text-xs tabular-nums whitespace-nowrap text-muted-foreground">
            {zonedClockLabel(hours, clockOriginMs)}
          </span>
        )}
      </div>
      {events.length > 0 && (
        <div className="pt-1 text-xs font-medium text-event" data-testid="hover-card-events">
          {events.join(' · ')}
        </div>
      )}
      {subtitle && (
        <div className="pt-1 pb-0.5 text-xs font-medium" data-testid="hover-card-subtitle">
          {subtitle}
        </div>
      )}
      <div
        className="grid gap-x-1.75 text-xs"
        data-testid="hover-card-rows"
        style={{ gridTemplateColumns: HOVER_CARD_COLUMNS }}
      >
        {rows.map((row, index) => {
          const heading =
            row.group !== undefined && row.group !== rows[index - 1]?.group ? row.group : null;
          const unit = showRowUnits ? formatUnitSymbol(row.unit) : null;
          const reportedUnit = formatUnitSymbol(row.reported?.unit);
          // Rendered, not a `title`: the card follows the cursor, so a native tooltip on it
          // never opens, and #637 asks for the reported value to be shown.
          const reportedLabel =
            row.nearby && row.value !== null && row.reported && reportedUnit !== unit
              ? `reported ${formatAssayValue(row.reported.value, row.censoring)}${
                  reportedUnit ? ` ${reportedUnit}` : ''
                }`
              : null;
          const quality = row.nearby && row.quality ? QUALITY_META[row.quality] : null;
          const observationTime =
            row.observationHours === null ? null : `@ ${timeLabel(row.observationHours)}`;
          const detail =
            row.pointNote ??
            (compact
              ? null
              : row.nearby
                ? [
                    row.observation ?? null,
                    row.value !== null && observationTime !== `@ ${timeLabel(hours)}`
                      ? observationTime
                      : null,
                    reportedLabel,
                  ]
                    .filter((part) => part !== null)
                    .join(' · ')
                : `no nearby observation · ${
                    observationTime === null
                      ? 'no observations in series'
                      : `nearest ${observationTime}`
                  }`);
          return (
            <div key={row.code} className="contents">
              {heading && (
                <span
                  // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
                  className="col-span-4 pt-1 text-[11px] font-medium text-muted-foreground"
                  data-testid="hover-card-group"
                >
                  {heading}
                </span>
              )}
              <span className={`self-start ${compact ? 'mt-[5px]' : 'mt-[7px]'}`}>
                <LineSample color={slotColor(row.slot)} dash={row.dash} />
              </span>
              {/* Wrapped, never truncated: rows that share a prefix differ only at the end. */}
              <span
                className={`min-w-0 break-words ${compact ? 'leading-4' : 'py-0.5 leading-4.25'}`}
              >
                {row.name}
              </span>
              <span
                className={`text-right font-mono tabular-nums whitespace-nowrap ${
                  compact ? 'h-4 text-xs leading-4' : 'h-[21px] text-mono leading-5.25'
                }`}
                data-testid={`hover-row-value-${row.code}`}
              >
                {compact && !row.nearby && (
                  <span className="text-muted-foreground">
                    <span aria-hidden="true">–</span>
                    <span className="sr-only">no nearby observation</span>
                  </span>
                )}
                {row.nearby && (row.valueText ?? formatAssayValue(row.value, row.censoring))}
                {row.nearby && row.value !== null && unit && (
                  <span className="text-xs text-muted-foreground"> {unit}</span>
                )}
              </span>
              {quality ? (
                <span
                  className={`text-center font-mono text-xs font-bold ${compact ? 'leading-4' : 'leading-5.25'} ${quality.textClass}`}
                >
                  <span aria-hidden="true">{quality.glyph}</span>
                  <span className="sr-only">{quality.label}</span>
                </span>
              ) : (
                <span />
              )}
              {detail && (
                <span
                  className="col-start-2 col-end-5 -mt-[2px] pb-0.5 leading-3.75 text-muted-foreground"
                  data-testid={`hover-row-detail-${row.code}`}
                >
                  {detail}
                </span>
              )}
            </div>
          );
        })}
      </div>
      {flagged.length > 0 && (
        <p className="mt-[5px] border-t pt-1.25 text-xs text-muted-foreground">
          <span aria-hidden="true">{QUALITY_META.good.glyph}</span> good ·{' '}
          {flagged.map((row, index) => {
            const meta = QUALITY_META[row.quality];
            return (
              <Fragment key={row.code}>
                {index > 0 && ', '}
                <span aria-hidden="true" className={meta.textClass}>
                  {meta.glyph}
                </span>
                <span className="sr-only">{meta.label}:</span> {row.name}
              </Fragment>
            );
          })}{' '}
          flagged by a quality rule
        </p>
      )}
    </div>,
    document.body
  );
}
