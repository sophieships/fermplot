'use client';

import { IconX } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { MetricPicker } from '@/features/runs/components/metric-picker';
import type { PlottableMetric } from '@/features/runs/lib/plottable-metrics';
import { formatUnitSymbol } from '@/lib/units';

interface MetricChipBarProps {
  metrics: readonly PlottableMetric[];
  selected: readonly PlottableMetric[];
  slotColor: (slot: number) => string;
  onChange: (codes: string[]) => void;
  showSwatch?: boolean;
  pickerLabel?: string;
  children?: ReactNode;
}

export function MetricChipBar({
  metrics,
  selected,
  slotColor,
  onChange,
  showSwatch = true,
  pickerLabel,
  children,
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
