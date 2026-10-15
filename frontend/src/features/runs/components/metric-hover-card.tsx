'use client';

import { Fragment } from 'react';
import {
  clockLabel,
  type RunTimeAxisMode,
  zonedClockLabel,
} from '@/components/charts/metric-panel-option';
import { formatElapsedHours, formatMeasurementValue } from '@/lib/format-measurement';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';

export interface MetricHoverRow {
  code: string;
  name: string;
  unit: string | null;
  value: number | null;
  observationHours: number | null;
  nearby: boolean;
  slot: number;
  quality?: Quality;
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
  position: HoverCardPosition;
  xMode?: RunTimeAxisMode;
  subtitle?: React.ReactNode;
  showRowUnits?: boolean;
  widthPx?: number;
  ref?: React.Ref<HTMLDivElement>;
}

export interface HoverCardPosition {
  left: number;
  top: number;
}

type Cursor = Pick<React.MouseEvent, 'clientX' | 'clientY'>;

const HOVER_CARD_WIDTH_PX = 304;
const HOVER_CARD_MARGIN_PX = 8;
const HOVER_CARD_OFFSET_PX = 12;

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

export function hoverCardPosition(cursor: Cursor, container: DOMRect): HoverCardPosition {
  return {
    left: clamp(
      cursor.clientX - container.left + HOVER_CARD_OFFSET_PX,
      HOVER_CARD_MARGIN_PX,
      Math.max(container.width - HOVER_CARD_WIDTH_PX - HOVER_CARD_MARGIN_PX, HOVER_CARD_MARGIN_PX)
    ),
    top: cursor.clientY - container.top + HOVER_CARD_OFFSET_PX,
  };
}

export function hoverCardPositionInColumn(
  cursor: Cursor,
  container: DOMRect,
  column: DOMRect,
  card: { widthPx: number; heightPx: number }
): HoverCardPosition {
  const cursorX = cursor.clientX - container.left;
  const cursorY = cursor.clientY - container.top;
  const columnLeft = column.left - container.left;
  const columnRight = column.right - container.left;
  const rightOfCursor = cursorX + HOVER_CARD_OFFSET_PX;
  const left =
    rightOfCursor + card.widthPx <= columnRight
      ? rightOfCursor
      : cursorX - HOVER_CARD_OFFSET_PX - card.widthPx;
  const belowCursor = cursorY + HOVER_CARD_OFFSET_PX;
  const top =
    belowCursor + card.heightPx <= container.height - HOVER_CARD_MARGIN_PX
      ? belowCursor
      : cursorY - HOVER_CARD_OFFSET_PX - card.heightPx;
  return {
    left: clamp(left, columnLeft, Math.max(columnRight - card.widthPx, columnLeft)),
    top: clamp(
      top,
      HOVER_CARD_MARGIN_PX,
      Math.max(container.height - card.heightPx, HOVER_CARD_MARGIN_PX)
    ),
  };
}

// One grid for every row, not one per row: separate grids size their value track from their
// own row, and the values then step in and out instead of forming a column.
const HOVER_CARD_COLUMNS = '12px minmax(0, 1fr) auto 14px';

// One card for the grid: every panel's ECharts tooltip is off (`showContent: false`).
// `pointer-events-none`: it sits over the panels it describes.
export function MetricHoverCard({
  hours,
  clockOriginMs,
  rows,
  slotColor,
  position,
  xMode = 'relative',
  subtitle,
  showRowUnits = true,
  widthPx = HOVER_CARD_WIDTH_PX,
  ref,
}: MetricHoverCardProps) {
  const timeLabel = (at: number) =>
    xMode === 'clock' && clockOriginMs !== null
      ? clockLabel(at, clockOriginMs)
      : formatElapsedHours(at);
  const flagged = rows.filter(
    (row): row is MetricHoverRow & { quality: Exclude<Quality, 'good'> } =>
      row.nearby && row.quality !== undefined && row.quality !== 'good'
  );

  return (
    <div
      ref={ref}
      role="tooltip"
      data-testid="metric-hover-card"
      className="pointer-events-none absolute z-30 rounded-md border bg-popover px-[9px] pt-[7px] pb-2 shadow-[0_1px_3px_color-mix(in_srgb,var(--foreground)_12%,transparent)]"
      style={{ left: position.left, top: position.top, width: widthPx }}
    >
      <div className="flex items-baseline justify-between gap-2 border-b pb-[5px]">
        <span className="font-mono text-[13px] font-medium tabular-nums whitespace-nowrap">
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
      {subtitle && (
        <div className="pt-1 pb-0.5 text-xs font-medium" data-testid="hover-card-subtitle">
          {subtitle}
        </div>
      )}
      <div
        className="grid gap-x-[7px] text-xs"
        data-testid="hover-card-rows"
        style={{ gridTemplateColumns: HOVER_CARD_COLUMNS }}
      >
        {rows.map((row) => {
          const unit = showRowUnits ? formatUnitSymbol(row.unit) : null;
          const reportedUnit = formatUnitSymbol(row.reported?.unit);
          // Rendered, not a `title`: the card follows the cursor, so a native tooltip on it
          // never opens, and #637 asks for the reported value to be shown.
          const reportedLabel =
            row.nearby && row.value !== null && row.reported && reportedUnit !== unit
              ? `reported ${formatMeasurementValue(row.reported.value)}${
                  reportedUnit ? ` ${reportedUnit}` : ''
                }`
              : null;
          const quality = row.nearby && row.quality ? QUALITY_META[row.quality] : null;
          const observationTime =
            row.observationHours === null ? null : `@ ${timeLabel(row.observationHours)}`;
          const detail = row.nearby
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
              }`;
          return (
            <div key={row.code} className="contents">
              <span
                aria-hidden="true"
                className="mt-[9px] h-[3px] w-3 self-start rounded-[2px]"
                style={{ backgroundColor: slotColor(row.slot) }}
              />
              {/* Wrapped, never truncated: rows that share a prefix differ only at the end. */}
              <span className="min-w-0 py-[2px] leading-[17px] break-words">{row.name}</span>
              <span
                className="h-[21px] text-right font-mono text-[13px] leading-[21px] tabular-nums whitespace-nowrap"
                data-testid={`hover-row-value-${row.code}`}
              >
                {row.nearby && formatMeasurementValue(row.value)}
                {row.nearby && row.value !== null && unit && (
                  <span className="text-xs text-muted-foreground"> {unit}</span>
                )}
              </span>
              {quality ? (
                <span
                  className={`text-center font-mono text-xs leading-[21px] font-bold ${quality.textClass}`}
                >
                  <span aria-hidden="true">{quality.glyph}</span>
                  <span className="sr-only">{quality.label}</span>
                </span>
              ) : (
                <span />
              )}
              {detail && (
                <span
                  className="col-start-2 col-end-5 -mt-[2px] pb-[2px] leading-[15px] text-muted-foreground"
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
        <p className="mt-[5px] border-t pt-[5px] text-xs text-muted-foreground">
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
    </div>
  );
}
