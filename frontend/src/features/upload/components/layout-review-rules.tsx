'use client';

import { MetricPicker } from '@/components/metric-picker';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { UnitPicker } from '@/features/runs/components/unit-picker';
import type { ChannelCandidates, PreviewSeries } from '@/lib/api/endpoints/source-files';
import { type IgnoreReason, IgnoreReasonSchema } from '@/lib/validation/source-profiles.schema';
import type { RulePreview } from '../hooks/use-rule-preview';
import { type ChannelChoice, candidatesOf } from '../lib/channel-choices';

const READ = 'read';
const SUGGESTED = 3;
const IGNORED: Readonly<Record<IgnoreReason, string>> = {
  setpoint: 'Ignore: setpoint',
  controller_output: 'Ignore: controller output',
  not_wanted: 'Ignore: not wanted',
};

function ChannelRule({
  channel,
  choice,
  candidates,
  disabled,
  onChoose,
}: {
  channel: string;
  choice: ChannelChoice;
  candidates: ChannelCandidates['candidates'];
  disabled: boolean;
  onChoose: (choice: ChannelChoice | null) => void;
}) {
  return (
    <div className="flex min-w-52 flex-col gap-1.5">
      <Select
        value={choice.action === 'ignore' ? choice.reason : READ}
        onValueChange={(value) => {
          const reason = IgnoreReasonSchema.safeParse(value);
          onChoose(reason.success ? { action: 'ignore', reason: reason.data } : null);
        }}
        disabled={disabled}
      >
        <SelectTrigger size="sm" className="w-52" aria-label={`Reading of ${channel}`}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={READ}>Read as a metric</SelectItem>
          {Object.entries(IGNORED).map(([reason, label]) => (
            <SelectItem key={reason} value={reason}>
              {label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {choice.action === 'metric' && (
        <>
          <MetricPicker
            className="w-52"
            ariaLabel={`Metric for ${channel}`}
            label={choice.metric?.name}
            placeholder="Assign metric…"
            disabled={disabled}
            selectedIds={choice.metric ? [choice.metric.id] : []}
            onSelect={(metric) =>
              onChoose({
                action: 'metric',
                metric: { id: metric.id, code: metric.code, name: metric.display_name },
                unitId: null,
              })
            }
          />
          {choice.metric ? (
            <UnitPicker
              metricCode={choice.metric.code}
              admissibleUnitIds={null}
              value={choice.unitId ?? ''}
              onValueChange={(unitId) => onChoose({ ...choice, unitId })}
              disabled={disabled}
              ariaLabel={`Unit for ${channel}`}
            />
          ) : (
            <div className="flex flex-wrap gap-1">
              {candidates.slice(0, SUGGESTED).map(({ metric }) => (
                <Button
                  key={metric.id}
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={disabled}
                  onClick={() => onChoose({ action: 'metric', metric, unitId: null })}
                >
                  {metric.name}
                </Button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** The rule controls for each series a person may set a rule on, none for the others. */
export function ruleControls(
  rules: RulePreview,
  channels: readonly ChannelCandidates[],
  disabled: boolean
) {
  return function ruleOf(series: PreviewSeries) {
    const choice = rules.choices.get(series.channel);
    return (
      choice && (
        <ChannelRule
          channel={series.channel}
          choice={choice}
          candidates={candidatesOf(channels, series)}
          disabled={disabled}
          onChoose={(next) => rules.choose(series.channel, next)}
        />
      )
    );
  };
}
