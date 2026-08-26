'use client';

import { IconDots } from '@tabler/icons-react';
import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import type { ECharts } from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useCallback, useMemo, useRef } from 'react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useChartTheme } from '@/lib/chart-theme';
import { formatUnitSymbol } from '@/lib/units';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  PANEL_CHART_HEIGHT_PX,
  panelSlotColor,
} from './metric-panel-option';

echarts.use([
  TooltipComponent,
  GridComponent,
  DataZoomComponent,
  MarkLineComponent,
  MarkAreaComponent,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

/** The card's own height, so a skeleton or a failed panel reserves exactly this box. */
export const PANEL_BODY_HEIGHT_PX = PANEL_CHART_HEIGHT_PX;

export interface MetricPanelProps {
  /** Everything the option builder needs; the panel adds only its chrome. */
  chart: Omit<MetricPanelInput, 'theme'>;
  /**
   * The `echarts.connect` group every panel in one grid shares.
   *
   * The cursor and the zoom are linked through it: ECharts forwards
   * `updateAxisPointer` and `dataZoom` to every other instance in the group, so one
   * pointer means one t on all of them.
   */
  groupId: string;
  /** The sentence under the plot — what was decimated, or that nothing was. */
  footnote: string;
  /** Elapsed hours under the cursor, or null when it leaves. */
  onCursorChange?: (hours: number | null) => void;
  onExportPng?: () => void;
  onViewAsTable?: () => void;
}

/** The axis-pointer event ECharts emits; only the x value is of interest here. */
interface UpdateAxisPointerEvent {
  axesInfo?: { axisDim: string; value: number }[];
}

/**
 * One metric, one axis, in one card (#568).
 *
 * A `<section>` with the metric's name, so a screen reader's landmark list is the list of
 * plotted metrics; the canvas carries its own name ("pH against elapsed hours") because a
 * bare canvas announces nothing at all.
 */
export function MetricPanel({
  chart,
  groupId,
  footnote,
  onCursorChange,
  onExportPng,
  onViewAsTable,
}: MetricPanelProps) {
  const theme = useChartTheme();
  const instanceRef = useRef<ECharts | null>(null);
  const unit = formatUnitSymbol(chart.unit);
  // Memoised, and the caller keeps `chart` stable across a hover: `echarts-for-react`
  // deep-compares `option` and calls `setOption(notMerge)` when it differs, which costs
  // the reader their zoom. Formatters are functions, so a rebuilt option never compares
  // equal — the memo is what makes "unchanged" possible at all.
  const option = useMemo(() => buildMetricPanelOption({ ...chart, theme }), [chart, theme]);

  const onChartReady = useCallback(
    (instance: ECharts) => {
      instanceRef.current = instance;
      // `group` is a property of the instance, not of the option, so it is set here and
      // not by the builder. `connect` is idempotent — it only marks the group live.
      instance.group = groupId;
      echarts.connect(groupId);
    },
    [groupId]
  );

  // Through a ref, so the object below never changes identity. `echarts-for-react`
  // disposes and re-creates the whole instance when `onEvents` is not deep-equal to the
  // previous one (`lib/core.js:39-45`), and two closures never are — so an inline handler
  // rebuilt the chart on every mousemove, which is why the axis pointer never survived
  // long enough to be seen.
  const cursorRef = useRef(onCursorChange);
  cursorRef.current = onCursorChange;
  const events = useMemo(
    () => ({
      updateAxisPointer: (event: UpdateAxisPointerEvent) => {
        const x = event.axesInfo?.find((axis) => axis.axisDim === 'x');
        // Reported from whichever panel the pointer moved over *and* from the panels the
        // group forwarded it to — every one of them carries the same t, so the grid can
        // take the first to arrive without asking which panel it came from.
        cursorRef.current?.(x ? Number(x.value) : null);
      },
      globalout: () => cursorRef.current?.(null),
    }),
    []
  );

  return (
    <section
      aria-label={chart.metricName}
      className="relative rounded-lg border bg-card px-3 py-2.5"
      data-testid="metric-panel"
      data-metric={chart.metricName}
    >
      <header className="flex h-6 items-center gap-1.5">
        <span
          aria-hidden="true"
          className="h-[3px] w-3 shrink-0 rounded-[2px]"
          style={{ backgroundColor: panelSlotColor(chart.slot, theme) }}
        />
        <span className="truncate text-sm font-medium">{chart.metricName}</span>
        {/* A dimensionless metric — pH, an optical density — shows nothing rather than a
            placeholder: it has no unit by nature, which is not the same as unknown. */}
        {unit && <span className="shrink-0 font-mono text-xs text-muted-foreground">{unit}</span>}
        <span className="flex-1" />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={`${chart.metricName} panel menu`}
              className="inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
            >
              <IconDots className="size-4" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem disabled={!onExportPng} onSelect={() => onExportPng?.()}>
              Export PNG
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!onViewAsTable} onSelect={() => onViewAsTable?.()}>
              View as table
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </header>
      <div
        className="mt-1"
        role="img"
        aria-label={`${chart.metricName} against elapsed hours`}
        style={{ height: PANEL_CHART_HEIGHT_PX }}
      >
        <ReactEChartsCore
          echarts={echarts}
          option={option}
          notMerge={true}
          onChartReady={onChartReady}
          onEvents={events}
          style={{ height: '100%', width: '100%' }}
        />
      </div>
      <p className="mt-1.5 text-xs text-muted-foreground">{footnote}</p>
    </section>
  );
}
