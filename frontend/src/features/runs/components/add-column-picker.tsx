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
  /** On for a column the table does not have, off for one it does. */
  onToggle: (column: MetricColumn) => void;
}

/**
 * "Add column": pick a metric, then tick what to reduce it to.
 *
 * Two steps rather than one flat list of metric x aggregation, because the second question
 * only makes sense once the first is answered — and a list of four hundred rows is not a
 * picker.
 *
 * The second step's rows are checkboxes, not buttons: a column a reader added is a column
 * they can take away, and until this was a toggle the only way out of one was to hand-edit
 * the URL — localStorage put it straight back on the next bare `/runs` (#570).
 */
export function AddColumnPicker({ metrics, columns, onToggle }: AddColumnPickerProps) {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<PlottableMetric>();
  const full = columns.length >= MAX_SUMMARY_COLUMNS;
  const capReason = `A page shows at most ${MAX_SUMMARY_COLUMNS} metric columns.`;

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
        {/* Never disabled, even at the cap: the picker is now also where a column is
            turned off, and locking the reader out of it at six columns would leave them
            with no way back to five. */}
        <button
          type="button"
          title={full ? capReason : undefined}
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
                // At the cap the columns already on the table stay tickable, so the way
                // to a seventh is visibly to give up one of the six.
                disabledReason: full && !selected ? capReason : undefined,
              };
            })}
            // The popover stays open through a tick: four aggregations of one metric is a
            // reasonable thing to want, and re-opening the picker for each is not.
            onSelect={(aggregation) =>
              onToggle({ code: chosen.code, aggregation: aggregation as RunSummaryAggregation })
            }
            footnote="Tick to add the column, untick to take it away. last is the value at the end of the run, not the largest one."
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
