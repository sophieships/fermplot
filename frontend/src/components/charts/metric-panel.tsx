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
  chart: Omit<MetricPanelInput, 'theme' | 'plotWidthPx'>;
  groupId: string;
  footnote: React.ReactNode;
  onCursorChange?: (hours: number | null) => void;
  onZoomChange?: (window: ChartWindow | null) => void;
  onExportPng?: () => void;
  onViewAsTable?: () => void;
  onExportCsv?: () => void;
  exportCsvLabel?: string;
  showSlotSwatch?: boolean;
  titleMeta?: React.ReactNode;
  titleDetail?: string;
  plotLabel?: string;
}

interface UpdateAxisPointerEvent {
  axesInfo?: { axisDim: string; value: number }[];
}

/** One metric on one axis, in one card (#568). */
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
  titleDetail,
  plotLabel,
}: MetricPanelProps) {
  const theme = useChartTheme();
  const unit = formatUnitSymbol(chart.unit);
  const plotRef = useRef<HTMLDivElement>(null);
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

  // Memoised: `echarts-for-react` deep-compares `option` and a differing one costs the
  // zoom, and a rebuilt option never compares equal because its formatters are functions.
  const option = useMemo(
    () => buildMetricPanelOption({ ...chart, theme, plotWidthPx }),
    [chart, plotWidthPx, theme]
  );

  const onChartReady = useCallback(
    (instance: ECharts) => {
      instance.group = groupId;
      echarts.connect(groupId);
    },
    [groupId]
  );

  // Refs, so `events` below keeps one identity: `echarts-for-react` disposes and
  // re-creates the instance when `onEvents` is not deep-equal (`lib/core.js:39-45`).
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
        <span className="truncate text-sm font-medium" title={titleDetail}>
          {chart.metricName}
        </span>
        {unit && <span className="shrink-0 font-mono text-xs text-muted-foreground">· {unit}</span>}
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
