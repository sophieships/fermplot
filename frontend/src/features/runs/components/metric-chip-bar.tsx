'use client';

import { IconX } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { MetricPicker } from '@/features/runs/components/metric-picker';
import type { PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import { formatUnitSymbol } from '@/lib/units';

interface MetricChipBarProps {
  metrics: readonly PlottableMetric[];
  selected: readonly PlottableMetric[];
  /** The colour of the metric's series on the chart; omitted or undefined draws no swatch. */
  swatchColor?: (code: string) => string | undefined;
  onChange: (codes: string[]) => void;
  pickerLabel?: string;
  children?: ReactNode;
}

export function MetricChipBar({
  metrics,
  selected,
  swatchColor,
  onChange,
  pickerLabel,
  children,
}: MetricChipBarProps) {
  const selectedCodes = selected.map((metric) => metric.code);

  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-1.5 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:pb-0.5"
      data-testid="metric-chip-bar"
    >
      {selected.map((metric) => {
        const unit = formatUnitSymbol(metric.unit);
        const color = swatchColor?.(metric.code);
        return (
          <span
            key={metric.code}
            className="inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-sm border bg-card pr-1 pl-2 text-xs font-medium whitespace-nowrap"
            data-testid="metric-chip"
          >
            {color && (
              <span
                aria-hidden="true"
                className="h-[3px] w-3 shrink-0 rounded-xs"
                style={{ backgroundColor: color }}
              />
            )}
            {metric.name}
            {unit && <span className="font-mono font-normal text-muted-foreground">{unit}</span>}
            <button
              type="button"
              aria-label={`Remove ${metric.name}`}
              onClick={() => onChange(selectedCodes.filter((code) => code !== metric.code))}
              // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
              className="inline-flex size-[18px] items-center justify-center rounded-[3px] text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
            >
              <IconX className="size-3" />
            </button>
          </span>
        );
      })}
      {children}
      <MetricPicker
        metrics={metrics}
        selected={selectedCodes}
        onApply={onChange}
        searchLabel={pickerLabel}
      />
    </div>
  );
}
