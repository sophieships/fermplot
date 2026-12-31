import { useRef } from 'react';
import type { QuantitySeries } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { formatMeasurementValue as number } from '@/lib/format-measurement';

export type Bounds = [string, string];

export function resolvedBounds(
  value: components['schemas']['QuantityPreview']['value'],
  role?: string | null
): Bounds {
  if ('inputs' in value) {
    const { result } = value;
    const window = value.inputs[role ?? 'concentration']?.window;
    return [
      String(
        result.actual_start_hours ?? result.fit?.actual_start_hours ?? window?.start_hours ?? ''
      ),
      String(result.actual_end_hours ?? result.fit?.actual_end_hours ?? window?.end_hours ?? ''),
    ];
  }
  const { window } = value;
  return [
    String(window.start_hours ?? window.event_hours ?? ''),
    String(window.end_hours ?? window.event_hours ?? ''),
  ];
}

export function QuantityPlot({
  series,
  alignWith,
  bounds,
  fixedStart,
  onChange,
}: {
  series: Pick<QuantitySeries, 'name' | 'points' | 'reading_count' | 'unit' | 'limits'>;
  alignWith?: Pick<QuantitySeries, 'points' | 'limits'>;
  bounds: Bounds;
  fixedStart?: number | null;
  onChange?: (next: Bounds) => void;
}) {
  const drag = useRef<number | null>(null);
  const { points, limits } = series;
  const readings = [...points, ...limits];
  const times = readings.map(([t]) => t);
  if (alignWith) times.push(...[...alignWith.points, ...alignWith.limits].map(([time]) => time));
  const [start, end] = bounds.map((v) => (v.trim() ? Number(v) : NaN));
  const valid = Number.isFinite(start) && Number.isFinite(end) && start <= end;
  if (fixedStart != null) times.push(fixedStart);
  if (valid && (!onChange || fixedStart != null)) times.push(start, end);
  const first = Math.min(...times);
  const last = Math.max(...times);
  const values = readings.map(([, value]) => value);
  const low = Math.min(...values),
    high = Math.max(...values);
  const x = (t: number) => 52 + (506 * (t - first)) / (last - first || 1);
  const y = (v: number) => 148 - (130 * (v - low)) / (high - low || 1);
  const left = Math.max(52, x(start)),
    right = Math.min(558, x(end));
  function move(event: React.PointerEvent<SVGSVGElement>) {
    if (!onChange || drag.current === null) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const hr =
      first +
      Math.min(1, Math.max(0, (((event.clientX - rect.left) * 600) / rect.width - 52) / 506)) *
        (last - first);
    if (fixedStart != null) {
      onChange([String(fixedStart), String(Math.max(fixedStart, hr))]);
      return;
    }
    const anchor = drag.current;
    onChange([String(Math.min(anchor, hr)), String(Math.max(anchor, hr))]);
  }
  return (
    <figure className="max-w-2xl text-xs text-muted-foreground">
      <figcaption>
        {series.name} ({series.unit}) · {series.reading_count} readings
        {series.reading_count > readings.length && ` · ${readings.length} plotted`}
      </figcaption>
      <svg
        role="img"
        aria-label={`${series.name} over time${valid ? `, window from ${start} to ${end} hours` : ''}`}
        viewBox="0 0 600 180"
        className={onChange ? 'w-full touch-none cursor-ew-resize select-none' : 'w-full'}
        onPointerDown={(e) => {
          if (!onChange) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const px = ((e.clientX - rect.left) * 600) / rect.width;
          const nearStart = valid && Math.abs(px - left) < 14,
            nearEnd = valid && Math.abs(px - right) < 14;
          drag.current = nearStart
            ? end
            : nearEnd
              ? start
              : first + Math.min(1, Math.max(0, (px - 52) / 506)) * (last - first);
          e.currentTarget.setPointerCapture(e.pointerId);
          move(e);
        }}
        onPointerMove={move}
        onPointerUp={() => {
          drag.current = null;
        }}
        onPointerCancel={() => {
          drag.current = null;
        }}
      >
        <title>{series.name} by elapsed hour</title>
        <path d="M52 18V148H558" stroke="currentColor" fill="none" />
        {valid && right >= left && (
          <g className="text-primary" fill="currentColor">
            <rect x={left} y={12} width={right - left} height={136} opacity=".12" />
            {[left, right].map((p, i) => (
              <path
                key={i === 0 ? 'start' : 'end'}
                d={`M${p} 12v136`}
                stroke="currentColor"
                strokeWidth={2}
              />
            ))}
          </g>
        )}
        {limits.map(([t, v, direction], i) => (
          <path
            key={`limit-${t}-${v}-${i}`}
            d={`M${x(t) - 4} ${y(v)}h8l-4 ${direction === 'left' ? 6 : -6}Z`}
            fill="currentColor"
            className="text-primary"
          >
            <title>
              {t} h · {direction === 'left' ? '<' : '>'}
              {v} {series.unit}
            </title>
          </path>
        ))}
        {points.map(([t, v], i) => (
          <circle
            key={`${t}:${v}:${i}`}
            cx={x(t)}
            cy={y(v)}
            r="2.6"
            fill="currentColor"
            className={valid && t >= start && t <= end ? 'text-primary' : 'text-muted-foreground'}
          >
            <title>
              {t} h · {v} {series.unit}
            </title>
          </circle>
        ))}
        <g fill="currentColor" fontSize="13">
          <text x={47} y={151} textAnchor="end">
            {number(low)}
          </text>
          {high !== low && (
            <text x={47} y={22} textAnchor="end">
              {number(high)}
            </text>
          )}
          <text x={52} y={167}>
            {number(first)} h
          </text>
          {first !== last && (
            <text x={558} y={167} textAnchor="end">
              {number(last)} h
            </text>
          )}
        </g>
      </svg>
    </figure>
  );
}
