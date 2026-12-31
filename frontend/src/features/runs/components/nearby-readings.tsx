import { useContext } from 'react';
import type { RunEventMarker } from '@/components/charts/event-label-placement';
import { NotePinContext } from '@/components/notes/note-pins';
import {
  formatMeasurement,
  formatMeasurementValue,
  formatTickValue,
} from '@/lib/format-measurement';
import { seriesCanUseRunAnnotations } from '@/lib/series-identity';
import { formatUnitSymbol } from '@/lib/units';
import { type Channel, nearestIndex, type Selection } from '../lib/reading-selection';

function offset(hours: number) {
  if (hours === 0) return 'Same time';
  const span = Math.abs(hours);
  const duration =
    span < 1 / 60
      ? formatMeasurementValue(span * 3600) + ' s'
      : span < 1
        ? formatMeasurementValue(span * 60) + ' min'
        : formatMeasurementValue(span) + ' h';
  return duration + (hours > 0 ? ' later' : ' earlier');
}

export function NearbyReadings({
  channels,
  channel,
  events,
  hours,
  radius,
  select,
}: {
  channels: Channel[];
  channel: Channel;
  hours: number;
  radius: number;
  events: RunEventMarker[];
  select: (selection: Selection) => void;
}) {
  const context = useContext(NotePinContext);
  const descriptor = channel.panel.descriptor;
  const native = descriptor.acquisition.native_origin;
  const runClock = seriesCanUseRunAnnotations(descriptor);
  const source = native.kind === 'source_relative' ? native.data_source_id : null;
  const items: { hours: number; label: string; detail?: string; pick?: Selection }[] = [];
  for (const other of channels) {
    if (other.panel.code === channel.panel.code || !other.rows.length) continue;
    const index = nearestIndex(other.rows, hours);
    const row = other.rows[index];
    const value = formatMeasurement(row.value, formatUnitSymbol(other.panel.unit), row.censoring);
    items.push({
      hours: row.hours,
      label: other.panel.name,
      detail: value,
      pick: { channel: other, index },
    });
  }
  for (const event of events) {
    if (Math.abs(event.hours - hours) <= radius)
      items.push({ hours: event.hours, label: event.label, detail: event.source });
  }
  for (const note of context?.notes ?? []) {
    if (!note.text || note.time_hours === null || Math.abs(note.time_hours - hours) > radius)
      continue;
    if (!runClock && (!source || (note.data_source_id ?? context?.source) !== source)) continue;
    items.push({ hours: note.time_hours, label: note.actor_name, detail: note.text });
  }
  if (!items.length) return null;
  items.sort((a, b) => Math.abs(a.hours - hours) - Math.abs(b.hours - hours));
  return (
    <section className="border-t pt-3">
      <h3 className="font-semibold">Nearby</h3>
      <ul className="divide-y">
        {items.map((item, i) => (
          <li key={i} className="py-2">
            <div className="flex flex-wrap items-baseline justify-between gap-x-2">
              {item.pick ? (
                <button
                  className="min-h-6 text-left text-primary underline underline-offset-4"
                  onClick={() => select(item.pick!)}
                >
                  {item.label}
                </button>
              ) : (
                <span className="font-medium">{item.label}</span>
              )}
              <span className="text-xs text-muted-foreground">
                {formatTickValue(item.hours, 1 / 3600)} h · {offset(item.hours - hours)}
              </span>
            </div>
            {item.detail && (
              <div className={item.pick ? 'font-mono' : 'whitespace-pre-wrap'}>{item.detail}</div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
