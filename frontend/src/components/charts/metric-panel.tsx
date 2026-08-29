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
import type { ECharts } from 'echarts/core';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useChartTheme } from '@/lib/chart-theme';
import { formatUnitSymbol } from '@/lib/units';
import { type ChartWindow, type DataZoomEvent, dataZoomWindow } from './chart-window';
import {
  buildMetricPanelOption,
  type MetricPanelInput,
  PANEL_CHART_HEIGHT_PX,
  PANEL_WIDTH,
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

export interface MetricPanelProps {
  /** Everything the option builder needs; the panel adds only its chrome. */
  chart: Omit<MetricPanelInput, 'theme' | 'plotWidthPx'>;
  /**
   * The `echarts.connect` group every panel in one grid shares.
   *
   * The cursor and the zoom are linked through it: ECharts forwards
   * `updateAxisPointer` and `dataZoom` to every other instance in the group, so one
   * pointer means one t on all of them.
   */
  groupId: string;
  /** The sentence under the plot — what was decimated, or that nothing was. */
  footnote: React.ReactNode;
  /** Elapsed hours under the cursor, or null when it leaves. */
  onCursorChange?: (hours: number | null) => void;
  /** Inclusive elapsed-hours window after an interactive zoom, or null at full extent. */
  onZoomChange?: (window: ChartWindow | null) => void;
  onExportPng?: () => void;
  onViewAsTable?: () => void;
  /**
   * Download this panel's numbers. Absent on Run detail, where the run's own export
   * covers it; present on Compare, where one panel is a cohort and the sheet is a sample.
   */
  onExportCsv?: () => void;
  /** What the CSV item says — it names how many runs are in the file. */
  exportCsvLabel?: string;
  /**
   * Whether the header wears the panel's colour slot.
   *
   * True on Run detail, where the slot *is* the metric. False on Compare, where colour
   * means the run: a swatch on the panel header would claim the metric owned one.
   */
  showSlotSwatch?: boolean;
  /** After the unit in the header — Compare's "· n runs". */
  titleMeta?: React.ReactNode;
  /** The canvas's accessible name. Defaults to "<metric> against elapsed hours". */
  plotLabel?: string;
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
  onZoomChange,
  onExportPng,
  onViewAsTable,
  onExportCsv,
  exportCsvLabel = 'Export CSV',
  showSlotSwatch = true,
  titleMeta,
  plotLabel,
}: MetricPanelProps) {
  const theme = useChartTheme();
  const unit = formatUnitSymbol(chart.unit);
  const plotRef = useRef<HTMLDivElement>(null);
  // The design width covers the option's first render; the layout effect replaces it with
  // the same content-box width the ECharts wrapper fills before a measured frame paints.
  const [plotWidthPx, setPlotWidthPx] = useState(PANEL_WIDTH);

  useLayoutEffect(() => {
    const element = plotRef.current;
    if (!element) return;
    const measure = (width: number) => {
      if (width > 0) setPlotWidthPx(width);
    };
    measure(element.clientWidth);
    const observer = new ResizeObserver(([entry]) => {
      if (entry) measure(entry.contentRect.width);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Memoised, and the caller keeps `chart` stable across a hover: `echarts-for-react`
  // deep-compares `option` and calls `setOption(notMerge)` when it differs, which costs
  // the reader their zoom. Formatters are functions, so a rebuilt option never compares
  // equal — the memo is what makes "unchanged" possible at all.
  const option = useMemo(
    () => buildMetricPanelOption({ ...chart, theme, plotWidthPx }),
    [chart, plotWidthPx, theme]
  );

  const onChartReady = useCallback(
    (instance: ECharts) => {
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
  const zoomRef = useRef(onZoomChange);
  zoomRef.current = onZoomChange;
  const domainRef = useRef(chart.xDomain);
  domainRef.current = chart.xDomain;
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
      datazoom: (event: DataZoomEvent) =>
        zoomRef.current?.(dataZoomWindow(event, domainRef.current)),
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
        {showSlotSwatch && (
          <span
            aria-hidden="true"
            className="h-[3px] w-3 shrink-0 rounded-[2px]"
            style={{ backgroundColor: panelSlotColor(chart.slot ?? 0, theme) }}
          />
        )}
        <span className="truncate text-sm font-medium">{chart.metricName}</span>
        {/* A dimensionless metric — pH, an optical density — shows nothing rather than a
            placeholder: it has no unit by nature, which is not the same as unknown. */}
        {unit && <span className="shrink-0 font-mono text-xs text-muted-foreground">{unit}</span>}
        {titleMeta}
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
            {onExportCsv && (
              <DropdownMenuItem onSelect={() => onExportCsv()}>{exportCsvLabel}</DropdownMenuItem>
            )}
            <DropdownMenuItem disabled={!onViewAsTable} onSelect={() => onViewAsTable?.()}>
              View as table
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </header>
      <div
        ref={plotRef}
        className="mt-1"
        role="img"
        aria-label={plotLabel ?? `${chart.metricName} against elapsed hours`}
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
