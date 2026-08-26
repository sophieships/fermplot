'use client';

import { IconColumns, IconFlask, IconWaveSine } from '@tabler/icons-react';
import { useState } from 'react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { formatUnitSymbol } from '@/lib/units';
import {
  MAX_SUMMARY_COLUMNS,
  type RunSummaryAggregation,
  RunSummaryAggregationSchema,
} from '@/lib/validation/runs.schema';
import { AGGREGATION_LABEL, type MetricColumn, metricColumnKey } from '../lib/metric-columns';
import {
  groupMetricsByCategory,
  metricNameWithoutUnit,
  type PlottableMetric,
} from '../lib/plottable-metrics';
import { PickerList, type PickerItem } from './picker-list';

/** The type icon a picker row wears, from the metric's data type. */
function typeIcon(metric: PlottableMetric) {
  if (metric.category === 'offline_assay') return IconFlask;
  return IconWaveSine;
}

interface AddColumnPickerProps {
  metrics: readonly PlottableMetric[];
  columns: readonly MetricColumn[];
  onAdd: (column: MetricColumn) => void;
}

/**
 * "Add column": pick a metric, then pick what to reduce it to.
 *
 * Two steps rather than one flat list of metric x aggregation, because the second question
 * only makes sense once the first is answered — and a list of four hundred rows is not a
 * picker.
 */
export function AddColumnPicker({ metrics, columns, onAdd }: AddColumnPickerProps) {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<PlottableMetric>();
  const full = columns.length >= MAX_SUMMARY_COLUMNS;

  const items: PickerItem[] = groupMetricsByCategory(metrics).flatMap((group) =>
    group.metrics.map((metric) => ({
      id: metric.code,
      label: metricNameWithoutUnit(metric.name, metric.unit),
      group: group.label,
      icon: typeIcon(metric),
      // Units live in the picker row and in the column header, never in a cell.
      note: formatUnitSymbol(metric.unit) ?? undefined,
      hint: formatUnitSymbol(metric.unit) ? undefined : 'no unit',
      keywords: metric.code,
      selected: columns.some((column) => column.code === metric.code),
    }))
  );

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setChosen(undefined);
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          disabled={full}
          title={
            full ? `A page shows at most ${MAX_SUMMARY_COLUMNS} metric columns.` : undefined
          }
          className="text-primary hover:bg-accent hover:border-primary focus-visible:ring-ring flex h-8 items-center gap-1.5 rounded-md border border-dashed px-2.5 text-sm font-medium transition-colors outline-none focus-visible:ring-2 disabled:pointer-events-none disabled:opacity-50"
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
            items={RunSummaryAggregationSchema.options.map((aggregation) => ({
              id: aggregation,
              label: `${metricNameWithoutUnit(chosen.name, chosen.unit)} · ${AGGREGATION_LABEL[aggregation]}`,
              note: formatUnitSymbol(chosen.unit) ?? undefined,
              selected: columns.some(
                (column) => metricColumnKey(column) === `${chosen.code}:${aggregation}`
              ),
            }))}
            onSelect={(aggregation) => {
              onAdd({ code: chosen.code, aggregation: aggregation as RunSummaryAggregation });
              setOpen(false);
              setChosen(undefined);
            }}
            footnote="last is the value at the end of the run, not the largest one."
          />
        ) : (
          <PickerList
            searchLabel="Search metrics"
            placeholder="Search metrics and attributes"
            items={items}
            emptyLabel="No metric in the reference matches."
            onSelect={(code) => {
              const metric = metrics.find((entry) => entry.code === code);
              if (metric) setChosen(metric);
            }}
            footnote="A numeric metric adds one column with an aggregate — last, max, mean or min. Units come from the mapping."
          />
        )}
      </PopoverContent>
    </Popover>
  );
}
