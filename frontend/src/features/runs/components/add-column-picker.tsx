'use client';

import { IconColumns, IconFlask, IconWaveSine } from '@tabler/icons-react';
import { useState } from 'react';
import { MetricSearchList } from '@/components/metric-picker';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import type { MetricListItem } from '@/lib/validation/metrics.schema';
import {
  type RunSummaryAggregation,
  RunSummaryAggregationSchema,
} from '@/lib/validation/run-summaries.schema';
import { MAX_SUMMARY_COLUMNS } from '@/lib/validation/runs.schema';
import { AGGREGATION_LABEL, type MetricColumn, metricColumnKey } from '../lib/metric-columns';
import { groupMetricsByCategory, type PlottableMetric } from '../lib/plottable-metrics';
import { PickerList } from '@/components/picker-list';

function typeIcon(metric: PlottableMetric) {
  if (metric.category === 'offline_assay') return IconFlask;
  return IconWaveSine;
}

interface AddColumnPickerProps {
  unitSymbols: ReadonlyMap<string, string>;
  columns: readonly MetricColumn[];
  onToggle: (column: MetricColumn) => void;
}

export function AddColumnPicker({ unitSymbols, columns, onToggle }: AddColumnPickerProps) {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<PlottableMetric>();
  const full = columns.length >= MAX_SUMMARY_COLUMNS;
  const capReason = `A page shows at most ${MAX_SUMMARY_COLUMNS} metric columns.`;

  const plottable = (metric: MetricListItem) => ({
    id: metric.id,
    code: metric.code,
    name: metric.display_name,
    unit: metric.default_unit_id ? (unitSymbols.get(metric.default_unit_id) ?? null) : null,
    category: metric.measurement_category ?? null,
  });

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setChosen(undefined);
      }}
    >
      <PopoverTrigger asChild>
        {/* Never disabled at the cap: this picker is also where a column is turned off. */}
        <button
          type="button"
          title={full ? capReason : undefined}
          className="text-primary hover:bg-accent hover:border-primary focus-visible:ring-ring flex h-8 items-center gap-1.5 rounded-md border border-dashed px-2.5 text-sm font-medium transition-colors outline-none focus-visible:ring-2"
        >
          <IconColumns aria-hidden="true" className="size-4" />
          Add column
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-86 p-0" align="end">
        {chosen ? (
          <PickerList
            searchLabel={`Choose what to show for ${chosen.name}`}
            placeholder="last, mean, min or max"
            multiple
            items={RunSummaryAggregationSchema.options.map((aggregation) => {
              const selected = columns.some(
                (column) => metricColumnKey(column) === `${chosen.code}:${aggregation}`
              );
              return {
                id: aggregation,
                label: `${metricNameWithoutUnit(chosen.name, chosen.unit)} · ${AGGREGATION_LABEL[aggregation]}`,
                note: formatUnitSymbol(chosen.unit) ?? undefined,
                selected,
                disabledReason: full && !selected ? capReason : undefined,
              };
            })}
            // The popover stays open through a tick: four aggregations of one metric is a reasonable ask.
            onSelect={(aggregation) =>
              onToggle({ code: chosen.code, aggregation: aggregation as RunSummaryAggregation })
            }
            footnote="last is the value at the end of the run, not the largest one."
          />
        ) : (
          <MetricSearchList
            placeholder="Search metrics"
            toItems={(page) =>
              groupMetricsByCategory(page.map(plottable)).flatMap((group) =>
                group.metrics.map((metric) => ({
                  id: metric.id,
                  label: metricNameWithoutUnit(metric.name, metric.unit),
                  group: group.label,
                  icon: typeIcon(metric),
                  note: formatUnitSymbol(metric.unit) ?? undefined,
                  hint: formatUnitSymbol(metric.unit) ? undefined : 'no unit',
                  selected: columns.some((column) => column.code === metric.code),
                }))
              )
            }
            onSelect={(metric) => setChosen(plottable(metric))}
          />
        )}
      </PopoverContent>
    </Popover>
  );
}
