import { IconMessageCircle } from '@tabler/icons-react';
import type { EChartsInstance } from 'echarts-for-react';
import { createContext, useContext, useLayoutEffect, useState } from 'react';
import { visibleMarkerPixel } from '@/components/charts/run-event-markers';
import type { Note } from '@/lib/api/endpoints/notes';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { ObservationOrigin } from '@/lib/validation/series.schema';

import type { ChartPin } from './note-composer';

export const NotePinContext = createContext<{
  notes: Note[];
  source?: string;
  add?: (pin: ChartPin) => void;
  show: (ids: string[]) => void;
} | null>(null);

type Group = { x: number; hours: number; ids: string[] };

export function NotePins({
  instance,
  origins,
  top,
  runClock = true,
}: {
  instance: EChartsInstance | null;
  origins: readonly ObservationOrigin[];
  top: number;
  runClock?: boolean;
}) {
  const context = useContext(NotePinContext);
  const notes = context?.notes;
  const timed =
    runClock ||
    origins.some((o) => o.kind === 'source_cell' && o.data_source_id === context?.source);
  const [groups, setGroups] = useState<Group[]>([]);
  useLayoutEffect(() => {
    if (!instance || instance.isDisposed() || !notes?.length) return;
    const columns = new Set(
      origins.flatMap((o) => (o.kind === 'source_cell' ? [o.data_source_id + o.column_name] : []))
    );
    const pins = notes
      .flatMap((n) =>
        n.time_hours !== null &&
        (n.data_source_id ? columns.has(n.data_source_id + n.column_name) : timed)
          ? [{ id: n.id, hours: n.time_hours }]
          : []
      )
      .sort((a, b) => a.hours - b.hours);
    let frame = '';
    const update = () => {
      const next: Group[] = [];
      const toPixel = (hours: number) => Number(instance.convertToPixel({ xAxisIndex: 0 }, hours));
      // Cursor movement also fires finished. Only zoom and resize move the pins.
      const height = instance.getHeight();
      const nextFrame = [instance.getWidth(), height, toPixel(0), toPixel(1)].join(' ');
      if (frame === nextFrame) return;
      frame = nextFrame;
      const inPlot = (x: number) => instance.containPixel({ gridIndex: 0 }, [x, height / 2]);
      for (const pin of pins) {
        const x = visibleMarkerPixel(pin.hours, toPixel, inPlot);
        if (x === null) continue;
        const last = next.at(-1);
        if (last && x - last.x < 24) last.ids.push(pin.id);
        else next.push({ x, hours: pin.hours, ids: [pin.id] });
      }
      setGroups(next);
    };
    update();
    instance.on('finished', update);
    return () => {
      if (!instance.isDisposed()) instance.off('finished', update);
    };
  }, [instance, notes, origins, timed]);
  if (!context || !instance || !notes?.length) return null;
  return groups.map(({ x, hours, ids }) => (
    <button
      key={ids[0]}
      type="button"
      className="absolute flex size-6 -translate-x-1/2 items-center justify-center rounded-full border bg-background text-xs font-medium shadow-sm hover:bg-accent"
      style={{ left: x, top }}
      aria-label={
        ids.length === 1
          ? `Open note at ${formatMeasurementValue(hours)} h`
          : `Open ${ids.length} notes near ${formatMeasurementValue(hours)} h`
      }
      onClick={() => context.show(ids)}
    >
      {ids.length === 1 ? <IconMessageCircle className="size-4" /> : ids.length}
    </button>
  ));
}
