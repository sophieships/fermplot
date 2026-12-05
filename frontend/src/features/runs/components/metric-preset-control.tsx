'use client';

import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { type MetricPresetId, offeredPresets, resolvePreset } from '../lib/metric-presets';

const UNAVAILABLE_REASON = 'No metrics from this preset are available.';

interface MetricPresetControlProps {
  preset: MetricPresetId;
  availableCodes: readonly string[];
  onPresetChange: (preset: MetricPresetId) => void;
}

export function MetricPresetControl({
  preset,
  availableCodes,
  onPresetChange,
}: MetricPresetControlProps) {
  return (
    <ToggleGroup
      type="single"
      value={preset}
      onValueChange={(value) =>
        value && value !== 'custom' && onPresetChange(value as MetricPresetId)
      }
      variant="segmented"
      aria-label="Metric preset"
    >
      {offeredPresets(preset).map(({ id, label }) => {
        const disabled = id !== 'custom' && resolvePreset(id, availableCodes).length === 0;
        const item = (
          <ToggleGroupItem
            key={id}
            value={id}
            disabled={disabled}
            aria-description={disabled ? UNAVAILABLE_REASON : undefined}
          >
            {label}
          </ToggleGroupItem>
        );
        return disabled ? (
          <Tooltip key={id}>
            <TooltipTrigger asChild>
              <span>{item}</span>
            </TooltipTrigger>
            <TooltipContent>{UNAVAILABLE_REASON}</TooltipContent>
          </Tooltip>
        ) : (
          item
        );
      })}
    </ToggleGroup>
  );
}
