'use client';

import { IconX } from '@tabler/icons-react';
import { MetricPicker } from '@/features/runs/components/metric-picker';
import type { PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import { formatUnitSymbol } from '@/lib/units';

interface MetricChipBarProps {
  /** Every metric this run carries, for the picker. */
  metrics: readonly PlottableMetric[];
  /** The plotted codes, in panel order — which is also colour order. */
  selected: readonly PlottableMetric[];
  /** The colour of the panel each chip stands for. */
  slotColor: (slot: number) => string;
  onChange: (codes: string[]) => void;
  /**
   * Whether a chip wears its panel's colour.
   *
   * True on Run detail, where a panel *is* a metric and the chip is the panel's handle.
   * False on Compare, where colour means the run: a swatch on a metric chip there would be
   * a second claim on the same channel, and the reader would have to learn which one wins.
   */
  showSwatch?: boolean;
  /** What the picker's trigger says. Compare's metrics are the cohort's, not one run's. */
  pickerLabel?: string;
}

/**
 * One chip per plotted metric, and the way to add another.
 *
 * The chips replace a card of 17 checkboxes: they say what is on screen rather than what
 * could be, they carry the panel's colour so a chip and its panel are the same object, and
 * removing one is one click instead of unchecking sixteen.
 */
export function MetricChipBar({
  metrics,
  selected,
  slotColor,
  onChange,
  showSwatch = true,
  pickerLabel,
}: MetricChipBarProps) {
  const selectedCodes = selected.map((metric) => metric.code);

  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-1.5 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:pb-0.5"
      data-testid="metric-chip-bar"
    >
      {selected.map((metric, slot) => {
        const unit = formatUnitSymbol(metric.unit);
        return (
          <span
            key={metric.code}
            className="inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-sm border bg-card pr-1 pl-2 text-xs font-medium whitespace-nowrap"
            data-testid="metric-chip"
          >
            {showSwatch && (
              <span
                aria-hidden="true"
                className="h-[3px] w-3 shrink-0 rounded-[2px]"
                style={{ backgroundColor: slotColor(slot) }}
              />
            )}
            {metric.name}
            {unit && <span className="font-mono font-normal text-muted-foreground">{unit}</span>}
            <button
              type="button"
              aria-label={`Remove ${metric.name}`}
              onClick={() => onChange(selectedCodes.filter((code) => code !== metric.code))}
              className="inline-flex size-[18px] items-center justify-center rounded-[3px] text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
            >
              <IconX className="size-3" />
            </button>
          </span>
        );
      })}
      <MetricPicker
        metrics={metrics}
        selected={selectedCodes}
        onApply={onChange}
        searchLabel={pickerLabel}
      />
    </div>
  );
}
