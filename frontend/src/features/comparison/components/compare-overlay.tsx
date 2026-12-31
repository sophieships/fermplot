import { CustomChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import type { EChartsInstance } from 'echarts-for-react';
import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { showChartCursor } from '@/components/charts/chart-cursor';
import { EChart } from '@/components/charts/echart';
import { FigureButton, visibleOption } from '@/components/charts/figure-menu';
import {
  type HoverCardAnchor,
  MetricHoverCard,
  type MetricHoverRow,
} from '@/components/charts/metric-hover-card';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { eventHoursNear, eventLabelsAt } from '@/components/charts/run-event-markers';
import { useChartZoom } from '@/components/charts/use-chart-zoom';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import {
  type CohortPlot,
  cohortHoverRows,
  cohortXDomain,
} from '@/features/comparison/lib/compare-cohort';
import {
  buildCompareOverlayOption,
  nearestOverlayHours,
  OVERLAY_CHART_HEIGHT_PX,
  type OverlayMetricChoice,
  overlayAxisGroup,
  overlayChoiceLabels,
  overlayChosenPanels,
  overlayEventMarkers,
  overlayLockedReason,
  overlayMetricChoices,
  overlayMetricDash,
  overlayPickerNote,
} from '@/features/comparison/lib/compare-overlay-option';
import { plotLabelWithRange } from '@/lib/chart-rules';
import { lightChartTheme, useChartTheme } from '@/lib/chart-theme';
import { countLabel, pluralize } from '@/lib/count-label';
import { formatUnitSymbol } from '@/lib/units';
import { type ComparisonGroup, MAX_OVERLAY_METRICS } from '@/lib/validation/runs.schema';

echarts.use([
  TooltipComponent,
  GridComponent,
  DataZoomComponent,
  MarkLineComponent,
  MarkAreaComponent,
  CustomChart,
  LineChart,
  ScatterChart,
  CanvasRenderer,
]);

const AXIS_SIDES = ['left', 'right'] as const;

type OverlayChoice = readonly [readonly string[] | null, (codes: readonly string[]) => void];

interface CompareOverlayProps {
  overlayNotes?: (code: string) => string[];
  panels: readonly CohortPlot[];
  cohortRunCount: number;
  group?: ComparisonGroup;
  xDomain: [number, number];
  xMode: 'relative' | 'clock';
  clockOriginMs: number | null;
  eventBands: readonly MetricPanelEventBand[];
  slotColor: (slot: number) => string;
  highlightRunId: string | null;
  /** The picked metrics, held by a caller that also saves them. Null until the user picks. */
  choice?: OverlayChoice;
  /** A saved overlay draws exactly the charts it was saved with. */
  fixed?: boolean;
}

export function CompareOverlay({
  overlayNotes,
  panels,
  cohortRunCount,
  group = 'run',
  xDomain,
  xMode,
  clockOriginMs,
  eventBands,
  slotColor,
  highlightRunId,
  choice,
  fixed = false,
}: CompareOverlayProps) {
  const member = group === 'treatment' ? 'treatment' : 'run';
  const theme = useChartTheme();
  const [cursorHours, setCursorHours] = useState<number | null>(null);
  const [pointer, setPointer] = useState<HoverCardAnchor | null>(null);
  const [eventHours, setEventHours] = useState<number | null>(null);
  const plotRef = useRef<HTMLDivElement>(null);

  // Null until the user picks: the default then follows the cohort's metrics as they change.
  const ownChoice = useState<readonly string[] | null>(null);
  const [chosenCodes, setChosenCodes] = choice ?? ownChoice;
  const chosen = useMemo(() => overlayChosenPanels(panels, chosenCodes), [panels, chosenCodes]);
  const choices = overlayMetricChoices(panels, chosen);
  const axes = useMemo(() => overlayAxisGroup(chosen), [chosen]);
  const build = useCallback(
    (theme: ReturnType<typeof lightChartTheme>) =>
      buildCompareOverlayOption({
        panels: chosen,
        xDomain,
        xMode,
        clockOriginMs,
        eventBands,
        theme,
      }),
    [chosen, xDomain, xMode, clockOriginMs, eventBands]
  );
  const option = useMemo(() => build(theme), [build, theme]);

  // The highlight merges into the live chart instead of rebuilding `option`, which would
  // reset the zoom. A layout effect, so a rebuilt option is faded again before it is painted.
  const [instance, setInstance] = useState<EChartsInstance | null>(null);
  const highlight = useCallback(
    (target: EChartsInstance) => {
      const faded = buildCompareOverlayOption({
        panels: chosen,
        xDomain,
        xMode,
        clockOriginMs,
        eventBands,
        theme,
        highlightRunId,
      });
      target.setOption({ series: faded.series }, { notMerge: false });
    },
    [chosen, xDomain, xMode, clockOriginMs, eventBands, theme, highlightRunId]
  );
  const highlightRef = useRef(highlight);
  highlightRef.current = highlight;
  useLayoutEffect(() => {
    if (instance) highlight(instance);
  }, [option, highlight, instance]);

  const plottedDomain = useMemo(() => cohortXDomain(chosen) ?? xDomain, [chosen, xDomain]);
  useChartZoom(instance, option, plottedDomain);

  const events = useMemo(() => {
    const clear = () => {
      setCursorHours(null);
      setEventHours(null);
    };
    // On zoom the pointer's time changed under it; the next pointer move sets a new one.
    return { datazoom: clear, globalout: clear };
  }, []);

  // Highlights here as well as in the effect: the wrapper paints the chart it keeps before the
  // re-render `setInstance` schedules.
  const onChartReady = useCallback((ready: EChartsInstance) => {
    ready.resize();
    highlightRef.current(ready);
    setInstance(ready);
  }, []);

  const plotted = axes.flat();
  const eventMarkers = useMemo(
    () => overlayEventMarkers({ xMode, eventBands, xDomain }, axes.flat()),
    [xMode, eventBands, xDomain, axes]
  );
  const trackPointer = useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      setPointer({ x: event.clientX, y: event.clientY });
      const plot = plotRef.current;
      if (!instance || instance.isDisposed() || !plot) return;
      const box = plot.getBoundingClientRect();
      const [x, y] = [event.clientX - box.left, event.clientY - box.top];
      if (!instance.containPixel({ gridIndex: 0 }, [x, y])) {
        setCursorHours(null);
        setEventHours(null);
        return;
      }
      const hoursAt = (px: number) => Number(instance.convertFromPixel({ xAxisIndex: 0 }, px));
      const onEvent = eventHoursNear(
        eventMarkers,
        x,
        (hours) => Number(instance.convertToPixel({ xAxisIndex: 0 }, hours)),
        (px) => instance.containPixel({ gridIndex: 0 }, [px, y])
      );
      const { left, right } = option.grid;
      setEventHours(onEvent);
      setCursorHours(
        onEvent ??
          nearestOverlayHours(axes.flat(), hoursAt(x), [hoursAt(left), hoursAt(box.width - right)])
      );
    },
    [instance, option, eventMarkers, axes]
  );

  // After the chart component applies a rebuilt option or a highlight, which drop the
  // pointer, and before the frame is painted.
  useLayoutEffect(() => {
    if (!instance || instance.isDisposed()) return;
    showChartCursor(instance, cursorHours, OVERLAY_CHART_HEIGHT_PX / 2);
  }, [cursorHours, option, highlight, instance]);

  const runCount = new Set(plotted.flatMap((panel) => panel.series.map((entry) => entry.runId)))
    .size;
  const rows: MetricHoverRow[] =
    cursorHours === null
      ? []
      : plotted.flatMap((panel) =>
          cohortHoverRows(panel, cursorHours, (entry) => `${entry.seriesName} · ${panel.name}`)
        );

  return (
    <section
      className="relative rounded-lg border bg-card px-3 py-2.5"
      aria-label="Overlay — one axis group"
      data-testid="compare-overlay"
      onMouseMove={trackPointer}
      onMouseLeave={() => {
        setCursorHours(null);
        setPointer(null);
        setEventHours(null);
      }}
    >
      <header className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
        <span className="text-sm font-medium">Overlay</span>
        <FigureButton
          read={() => ({
            name: 'comparison-overlay-' + plotted.map((p) => p.name).join('-'),
            panels: [
              {
                title: axes
                  .flatMap((group, index) =>
                    group.map((panel) =>
                      [
                        panel.name,
                        formatUnitSymbol(panel.unit),
                        axes.length > 1 ? AXIS_SIDES[index] : null,
                      ]
                        .filter(Boolean)
                        .join(' ')
                    )
                  )
                  .join(' · '),
                notes: [
                  `${runCount} of ${cohortRunCount} ${pluralize(cohortRunCount, member)}`,
                  ...plotted.flatMap((p) => overlayNotes?.(p.code) ?? []),
                ],
                option: visibleOption(build(lightChartTheme()), instance),
              },
            ],
          })}
        />
        <span className="text-xs text-muted-foreground">
          ·{' '}
          {runCount !== cohortRunCount && (
            <>
              <span className="font-mono tabular-nums">{runCount}</span> of{' '}
              <span className="font-mono tabular-nums">{cohortRunCount}</span>{' '}
              {pluralize(cohortRunCount, member)} ·{' '}
            </>
          )}
          <span className="font-mono tabular-nums">{plotted.length}</span>{' '}
          {pluralize(plotted.length, 'metric')}
        </span>
        <span className="flex-1" />
        {axes.map((group, index) => (
          <span key={AXIS_SIDES[index]} className="flex items-center gap-2 text-xs">
            {group.map((panel) => (
              <span
                key={panel.code}
                className="flex items-center gap-1.5"
                data-testid="overlay-metric-key"
              >
                <MetricLineSample dash={overlayMetricDash(plotted.indexOf(panel))} />
                {panel.name}
              </span>
            ))}
            {formatUnitSymbol(group[0]?.unit ?? null) && (
              <span className="font-mono text-muted-foreground">
                {formatUnitSymbol(group[0].unit)}
              </span>
            )}
            <span className="text-muted-foreground">{AXIS_SIDES[index]}</span>
          </span>
        ))}
      </header>
      {!fixed && panels.length > 1 && (
        <OverlayMetricPicker choices={choices} onChange={setChosenCodes} />
      )}
      <div
        ref={plotRef}
        className="mt-1"
        role="img"
        aria-label={plotLabelWithRange(
          `${countLabel(plotted.length, 'metric')} for ${countLabel(runCount, member)} on one axis group`,
          option.yAxis
        )}
        style={{ height: OVERLAY_CHART_HEIGHT_PX }}
      >
        <EChart
          echarts={echarts}
          option={option}
          notMerge={true}
          onChartReady={onChartReady}
          onEvents={events}
          style={{ height: '100%', width: '100%' }}
        />
      </div>
      {cursorHours !== null && pointer && rows.length > 0 && (
        <MetricHoverCard
          hours={cursorHours}
          clockOriginMs={clockOriginMs}
          xMode={xMode}
          events={eventHours === null ? [] : eventLabelsAt(eventMarkers, eventHours)}
          rows={rows}
          slotColor={slotColor}
          anchor={pointer}
        />
      )}
    </section>
  );
}

/** The legend's line sample, in the dash the chart draws that metric with. */
function MetricLineSample({ dash }: { dash: readonly number[] | null }) {
  return (
    <svg width="14" height="4" aria-hidden="true">
      <line
        x1="0"
        y1="2"
        x2="14"
        y2="2"
        stroke="currentColor"
        strokeWidth="1.5"
        className="text-muted-foreground"
        strokeDasharray={dash?.join(' ')}
      />
    </svg>
  );
}

interface OverlayMetricPickerProps {
  choices: readonly OverlayMetricChoice[];
  onChange: (codes: string[]) => void;
}

/** One toggle per selected metric; the label states the limit and the note names what is left out. */
function OverlayMetricPicker({ choices, onChange }: OverlayMetricPickerProps) {
  const labelId = useId();
  const noteId = useId();
  const note = overlayPickerNote(choices);
  const labels = overlayChoiceLabels(choices);
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1">
      <span id={labelId} className="text-xs text-muted-foreground">
        Overlay {MAX_OVERLAY_METRICS} metrics at most
      </span>
      <ToggleGroup
        type="multiple"
        aria-labelledby={labelId}
        aria-describedby={note ? noteId : undefined}
        value={choices.filter((choice) => choice.chosen).map((choice) => choice.panel.code)}
        onValueChange={onChange}
        variant="segmented"
        className="flex-wrap"
      >
        {choices.map((choice, index) => (
          <ToggleGroupItem
            key={choice.panel.code}
            value={choice.panel.code}
            disabled={choice.locked !== null}
            title={overlayLockedReason(choice) ?? undefined}
          >
            {labels[index]}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
      {note && (
        <p id={noteId} className="basis-full text-xs text-muted-foreground">
          {note}
        </p>
      )}
    </div>
  );
}
