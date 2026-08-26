'use client';

import { Fragment } from 'react';
import { clockLabel, type RunTimeAxisMode } from '@/components/charts/metric-panel-option';
import { formatElapsedHours, formatMeasurementValue } from '@/lib/format-measurement';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';

export interface MetricHoverRow {
  code: string;
  name: string;
  unit: string | null;
  /** The nearest recorded value to the cursor, or null where the record has a gap. */
  value: number | null;
  slot: number;
  /**
   * The quality of the value shown, where it is known.
   *
   * Known for an offline result, which carries its own flag; undefined for a point of a
   * curated series, because `GET /runs/{id}/data` returns times and values and no
   * per-point quality. A glyph invented for those would assert a check that was never run.
   */
  quality?: Quality;
}

interface MetricHoverCardProps {
  hours: number;
  /** Epoch ms of elapsed hour 0, for the wall-clock line. Null when the run has no start. */
  runStartMs: number | null;
  rows: readonly MetricHoverRow[];
  slotColor: (slot: number) => string;
  /** Placement inside the grid, in px from its top-left. */
  position: { left: number; top: number };
  /**
   * What the cursor's x means.
   *
   * `relative` is elapsed hours and reads `t = 186.0 h`, which is the run page. `clock` is
   * an absolute axis, where "elapsed hours" is not a thing the reader can be told — the
   * title becomes the wall-clock time itself.
   */
  xMode?: RunTimeAxisMode;
  /**
   * A line between the title and the rows.
   *
   * Compare's rows are runs, so the card has to name the metric they are values *of*;
   * on Run detail each row already carries its own metric name and this stays empty.
   */
  subtitle?: React.ReactNode;
  /**
   * Whether each row repeats its own unit beside the value.
   *
   * On Run detail a row *is* a metric, and `g/L` belongs to the number next to it. On a
   * cohort panel every row is a run of the one metric the subtitle already names in mono,
   * so six rows reading `1.427 g/L` print one fact six more times.
   */
  showRowUnits?: boolean;
}

/**
 * One card for the whole grid, not one per panel.
 *
 * The panels share a cursor, so they share a reading: four tooltips for one t would be
 * four answers to one question, and three of them would be off screen. Every panel's
 * ECharts tooltip is turned off (`showContent: false`) and this is rendered instead, from
 * the same t the axis pointer reported.
 *
 * `pointer-events-none`, because it sits over the panels it is describing and must never
 * be the thing the pointer is on.
 */
export function MetricHoverCard({
  hours,
  runStartMs,
  rows,
  slotColor,
  position,
  xMode = 'relative',
  subtitle,
  showRowUnits = true,
}: MetricHoverCardProps) {
  // Narrowed by the predicate, so the footer can name each row's *own* quality: a card
  // holding one suspect and one bad reading used to take the first one's word for both.
  const flagged = rows.filter(
    (row): row is MetricHoverRow & { quality: Exclude<Quality, 'good'> } =>
      row.quality !== undefined && row.quality !== 'good'
  );

  return (
    <div
      role="tooltip"
      data-testid="metric-hover-card"
      className="pointer-events-none absolute z-30 w-[304px] rounded-md border bg-popover px-[9px] pt-[7px] pb-2 shadow-[0_1px_3px_color-mix(in_srgb,var(--foreground)_12%,transparent)]"
      style={{ left: position.left, top: position.top }}
    >
      <div className="flex items-baseline justify-between gap-2 border-b pb-[5px]">
        <span className="font-mono text-[13px] font-medium tabular-nums whitespace-nowrap">
          {xMode === 'clock' && runStartMs !== null
            ? clockLabel(hours, runStartMs)
            : formatElapsedHours(hours)}
        </span>
        {xMode === 'relative' && runStartMs !== null && (
          <span className="font-mono text-xs tabular-nums whitespace-nowrap text-muted-foreground">
            {clockLabel(hours, runStartMs)}
          </span>
        )}
      </div>
      {subtitle && (
        <div className="pt-1 pb-0.5 text-xs font-medium" data-testid="hover-card-subtitle">
          {subtitle}
        </div>
      )}
      {rows.map((row) => {
        const unit = showRowUnits ? formatUnitSymbol(row.unit) : null;
        const quality = row.quality ? QUALITY_META[row.quality] : null;
        return (
          <div
            key={row.code}
            className="grid h-[21px] items-center gap-[7px] text-xs"
            style={{ gridTemplateColumns: '12px 1fr auto 14px' }}
          >
            <span
              aria-hidden="true"
              className="h-[3px] w-3 rounded-[2px]"
              style={{ backgroundColor: slotColor(row.slot) }}
            />
            <span className="truncate">{row.name}</span>
            <span className="font-mono text-[13px] tabular-nums">
              {formatMeasurementValue(row.value)}
              {unit && row.value !== null && (
                <span className="text-xs text-muted-foreground"> {unit}</span>
              )}
            </span>
            {/* Glyph and title, never colour alone: the flag has to reach a reader who
                cannot tell green from amber, and a greyscale print. */}
            {quality ? (
              <span className={`text-center font-mono text-xs font-bold ${quality.textClass}`}>
                <span aria-hidden="true">{quality.glyph}</span>
                <span className="sr-only">{quality.label}</span>
              </span>
            ) : (
              <span />
            )}
          </div>
        );
      })}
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
                {/* The word, for a reader who gets no glyph and no colour. */}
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
