import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';

interface Readings {
  points: readonly [number, number | null][];
  assayPoints?: readonly { hours: number; value: number }[];
}

interface AxisMetric {
  name: string;
  unit: string | null;
  series: readonly Readings[];
}

interface MinimumSpan {
  span: number;
  floor?: number;
}

function agitationSpan(series: readonly Readings[], window?: readonly [number, number]): number {
  let sum = 0;
  let count = 0;
  function add(hours: number, value: number | null) {
    if (window && (hours < window[0] || hours > window[1])) return;
    if (value === null || !Number.isFinite(value)) return;
    sum += value;
    count++;
  }
  // Flagged markers repeat readings already on the line.
  for (const entry of series) {
    for (const [hours, value] of entry.points) add(hours, value);
    for (const point of entry.assayPoints ?? []) add(point.hours, point.value);
  }
  return count ? (sum / count) * 0.1 : 0;
}

function minimumSpan(
  { name, unit, series }: AxisMetric,
  window?: readonly [number, number]
): MinimumSpan {
  // Panel titles can include an acquisition suffix, and board figures retain the unit.
  const metric = metricNameWithoutUnit(name.split(' · ')[0], unit).trim().toLowerCase();
  const symbol = formatUnitSymbol(unit);
  switch (metric) {
    case 'ph':
    case 'acidity':
    case 'acidity (ph)':
      return { span: 0.5 };
    case 'temperature':
    case 'temp':
      return { span: symbol === '°F' ? 3.6 : 2 };
    case 'do':
    case 'dissolved oxygen':
      return { span: symbol?.includes('%') ? 20 : 0, floor: 0 };
    case 'agitation':
    case 'agitation rate':
      return { span: agitationSpan(series, window), floor: 0 };
    default:
      return { span: 0 };
  }
}

export function controlledYSpan(
  metrics: readonly AxisMetric[],
  window?: readonly [number, number]
): MinimumSpan {
  return metrics.reduce<MinimumSpan>(
    (widest, metric) => {
      const candidate = minimumSpan(metric, window);
      return candidate.span > widest.span ? candidate : widest;
    },
    { span: 0 }
  );
}

/** Only override automatic bounds when the data would otherwise fill a narrower range. */
export function expandedYDomain(
  [low, high]: readonly [number, number],
  { span, floor }: MinimumSpan
): [number, number] | undefined {
  if (!Number.isFinite(high - low) || !Number.isFinite(span) || high - low >= span)
    return undefined;
  const centered = low - (span - (high - low)) / 2;
  const min = floor !== undefined && low >= floor ? Math.max(floor, centered) : centered;
  return [min, min + span];
}
