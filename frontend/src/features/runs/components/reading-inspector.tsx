import type { EChartsInstance } from 'echarts-for-react';
import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import {
  type ChartWindow,
  type DataZoomEvent,
  dataZoomWindow,
} from '@/components/charts/chart-window';
import type { RunEventMarker } from '@/components/charts/event-label-placement';
import { zonedClockLabel } from '@/components/charts/metric-panel-option';
import { NotePinContext } from '@/components/notes/note-pins';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet';
import { useIsMobile } from '@/hooks/use-mobile';
import { formatMeasurement, formatTickValue } from '@/lib/format-measurement';
import { observationOriginLabel, seriesClockOriginMs } from '@/lib/series-identity';
import { QUALITY_META } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import {
  type Channel,
  firstAt,
  type MetricTableRow,
  pickReading,
  readingChannels,
  type Selection,
} from '../lib/reading-selection';
import type { MetricPanelSpec } from './metric-panel-grid';
import { NearbyReadings } from './nearby-readings';
import { ReadingSource } from './reading-source';

export function readingInspector(
  axes: MetricPanelSpec[][],
  log: (panel: MetricPanelSpec, axis: number) => boolean,
  domain: ChartWindow,
  events: RunEventMarker[]
) {
  const channels = readingChannels(axes, log);
  return function inspect(instance: EChartsInstance, slot?: number) {
    return (
      <ReadingInspector
        instance={instance}
        channels={channels}
        slot={slot}
        domain={domain}
        events={events}
      />
    );
  };
}

function readingValue(channel: Channel, row: MetricTableRow) {
  return formatMeasurement(row.value, formatUnitSymbol(channel.panel.unit), row.censoring);
}

function ReadingInspector({
  instance,
  channels,
  slot,
  domain,
  events,
}: {
  instance: EChartsInstance;
  channels: Channel[];
  slot?: number;
  domain: ChartWindow;
  events: RunEventMarker[];
}) {
  const mobile = useIsMobile();
  const [selected, select] = useState<Selection | null>(null);
  const zoom = useRef<ChartWindow | null>(null);
  const plotted = useMemo(
    () => (slot === undefined ? channels : [channels[slot]]),
    [channels, slot]
  );
  const [start, end] = domain;
  useEffect(() => {
    zoom.current = null;
    const update = (event: unknown) => {
      zoom.current = dataZoomWindow(event as DataZoomEvent, [start, end]);
    };
    instance.on('datazoom', update);
    return () => {
      if (!instance.isDisposed()) instance.off('datazoom', update);
    };
  }, [instance, start, end]);
  useEffect(() => {
    const canvas = instance.getZr();
    const click = ({ offsetX, offsetY }: { offsetX: number; offsetY: number }) => {
      const hit = pickReading(instance, plotted, zoom.current ?? domain, offsetX, offsetY);
      if (hit) select(hit);
    };
    canvas.on('click', click);
    return () => {
      if (!instance.isDisposed()) canvas.off('click', click);
    };
  }, [instance, plotted, domain]);

  function open(value: boolean) {
    if (!value) return select(null);
    const [left, right] = zoom.current ?? domain;
    for (const channel of plotted) {
      const index = firstAt(channel.rows, left);
      if (channel.rows[index]?.hours <= right) return select({ channel, index });
    }
  }
  if (!plotted.some((channel) => channel.rows.length)) return null;
  return (
    <Sheet open={!!selected} onOpenChange={open}>
      <SheetTrigger asChild>
        <Button
          size="xs"
          variant="link"
          aria-label={
            slot === undefined
              ? 'Inspect overlay reading'
              : 'Inspect ' + channels[slot].panel.name + ' reading'
          }
        >
          Inspect reading
        </Button>
      </SheetTrigger>
      {selected && (
        <SheetContent
          side={mobile ? 'bottom' : 'right'}
          variant="flush"
          className="max-h-[85dvh] overflow-y-auto wrap-anywhere data-[side=right]:max-h-none data-[side=right]:w-full"
        >
          <ReadingDetail
            selected={selected}
            select={select}
            domain={zoom.current ?? domain}
            channels={channels}
            events={events}
          />
        </SheetContent>
      )}
    </Sheet>
  );
}

function ReadingDetail({
  selected: { channel, index },
  select,
  domain,
  channels,
  events,
}: {
  selected: Selection;
  select: (selection: Selection | null) => void;
  domain: ChartWindow;
  channels: Channel[];
  events: RunEventMarker[];
}) {
  const notes = useContext(NotePinContext);
  const { rows, panel } = channel;
  const row = rows[index];
  const { hours, quality, observationOrigin: origin } = row;
  const clock = seriesClockOriginMs(panel.descriptor);
  const first = firstAt(rows, domain[0]);
  const max = firstAt(rows, domain[1], true) - 1;
  const time = formatTickValue(hours, 1 / 3600) + ' h';
  const value = readingValue(channel, row);
  return (
    <>
      <SheetHeader reserveCloseSpace>
        <SheetTitle>{panel.name}</SheetTitle>
        <SheetDescription className="sr-only">
          Selected reading and nearby activity
        </SheetDescription>
      </SheetHeader>
      <div className="space-y-3 px-4 pb-5 text-sm">
        <div aria-live="polite" aria-atomic="true">
          <div className="font-mono text-xl font-medium">{value}</div>
          <div className="tabular-nums">
            {time}
            {clock !== null && ' · ' + zonedClockLabel(hours, clock)}
          </div>
          {quality && (
            <div>
              Quality ·{' '}
              <span className={QUALITY_META[quality].textClass}>{QUALITY_META[quality].label}</span>
            </div>
          )}
        </div>
        {max > first && (
          <input
            type="range"
            aria-label="Reading"
            aria-valuetext={time + ' · ' + value}
            min={first}
            max={max}
            value={index}
            onChange={(e) => select({ channel, index: e.target.valueAsNumber })}
            className="block h-7 w-full accent-primary"
          />
        )}
        {origin.kind === 'source_cell' ? (
          <ReadingSource
            key={panel.code + ':' + index}
            run={panel.descriptor.acquisition.run_id}
            cell={origin}
            hours={hours}
          />
        ) : (
          <div>{observationOriginLabel(origin)}</div>
        )}
        {notes?.add && (origin.kind === 'source_cell' || clock !== null) && (
          <Button
            size="sm"
            onClick={() => {
              select(null);
              notes.add?.({
                hours,
                channel: panel.name,
                point:
                  origin.kind === 'source_cell'
                    ? {
                        data_source_id: origin.data_source_id,
                        column_name: origin.column_name,
                        row_index: origin.row_index,
                      }
                    : undefined,
              });
            }}
          >
            Add note
          </Button>
        )}
        <NearbyReadings
          channels={channels}
          channel={channel}
          hours={hours}
          radius={(domain[1] - domain[0]) / 20}
          events={events}
          select={select}
        />
      </div>
    </>
  );
}
