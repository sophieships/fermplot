import type { ChannelCandidates, PreviewSeries } from '@/lib/api/endpoints/source-files';
import { humanizeCode } from '@/lib/status';
import type { ChannelRules, IgnoreReason } from '@/lib/validation/source-profiles.schema';

export function metricQuestion(
  channel: string,
  candidates: readonly string[],
  unit?: string | null
) {
  const label = unit && !channel.includes(unit) ? `${channel} [${unit}]` : channel;
  return `Which metric fits ${label}? ${candidates.map(humanizeCode).join(', ')}`;
}

interface ChosenMetric {
  id: string;
  code: string;
  name: string;
}

/** A channel read as a metric in a unit, either still unset, or ignored for a reason. */
export type ChannelChoice =
  | { action: 'metric'; metric: ChosenMetric | null; unitId: string | null }
  | { action: 'ignore'; reason: IgnoreReason };

export type ChannelChoices = ReadonlyMap<string, ChannelChoice>;

function seedChoice({ binding }: PreviewSeries): ChannelChoice {
  const metric = binding?.metric ?? null;
  const unitId =
    metric && binding?.unit_resolution === 'resolved' ? (binding.unit?.id ?? null) : null;
  return { action: 'metric', metric, unitId };
}

/** Each editable series' choice: the person's, else the metric and unit the resolver binds. */
export function choicesFor(
  series: readonly PreviewSeries[],
  edits: Readonly<Record<string, ChannelChoice>>,
  editable: (channel: string) => boolean,
  seed = seedChoice
): ChannelChoices {
  return new Map(
    series
      .filter((row) => editable(row.channel))
      .map((row) => [row.channel, edits[row.channel] ?? seed(row)])
  );
}

/** The rules the choices make; a metric with no unit yet makes none. */
export function rulesOf(choices: ChannelChoices): ChannelRules {
  const rules: ChannelRules = {};
  for (const [channel, choice] of choices) {
    if (choice.action === 'ignore') {
      rules[channel] = { action: 'ignore', reason: choice.reason };
    } else if (choice.metric && choice.unitId) {
      rules[channel] = { action: 'metric', metric_id: choice.metric.id, unit_id: choice.unitId };
    }
  }
  return rules;
}

/** The first channel read as a metric whose unit is unset or not yet among the units shown. */
export function unitMissing(choices: ChannelChoices, shown: ReadonlySet<string>): string | null {
  for (const [channel, choice] of choices) {
    if (choice.action !== 'metric' || choice.metric === null) continue;
    if (choice.unitId === null || !shown.has(choice.unitId)) return channel;
  }
  return null;
}

/** The catalogue metrics a series' channel name resembles, by name, else by its column. */
export function candidatesOf(
  channels: readonly ChannelCandidates[],
  series: PreviewSeries
): ChannelCandidates['candidates'] {
  const named = channels.find((entry) => entry.channel === series.channel);
  const placed = channels.find((entry) => entry.column_position === series.column_position);
  return (named ?? placed)?.candidates ?? [];
}
