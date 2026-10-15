'use client';

import { IconX } from '@tabler/icons-react';
import { countLabel } from '@/lib/count-label';
import type { RunEligibilityExclusion } from '@/lib/validation/runs.schema';

export interface UnavailableMetric {
  code: string;
  name: string;
  assaysWithoutCanonicalUnit: number;
  observationsWithoutCanonicalUnit: number;
  otherWithheld: number;
}

/** Requested metrics whose results in this run are all withheld, with the counts that say why. */
export function unavailableMetrics(
  codes: readonly string[],
  names: ReadonlyMap<string, string>,
  observationExclusions: readonly RunEligibilityExclusion[],
  assayExclusions: readonly RunEligibilityExclusion[]
): UnavailableMetric[] {
  return codes.flatMap((code) => {
    const metric: UnavailableMetric = {
      code,
      name: names.get(code) ?? code,
      assaysWithoutCanonicalUnit: 0,
      observationsWithoutCanonicalUnit: 0,
      otherWithheld: 0,
    };
    for (const [entries, key] of [
      [assayExclusions, 'assaysWithoutCanonicalUnit'],
      [observationExclusions, 'observationsWithoutCanonicalUnit'],
    ] as const) {
      for (const entry of entries) {
        if (entry.variable_name !== code) continue;
        if (entry.ineligibility_reason === 'canonical_unit_missing') metric[key] += entry.count;
        else metric.otherWithheld += entry.count;
      }
    }
    const withheld =
      metric.assaysWithoutCanonicalUnit +
      metric.observationsWithoutCanonicalUnit +
      metric.otherWithheld;
    return withheld > 0 ? [metric] : [];
  });
}

function reason(metric: UnavailableMetric): string {
  const missing = [
    metric.assaysWithoutCanonicalUnit > 0 &&
      countLabel(metric.assaysWithoutCanonicalUnit, 'assay result'),
    metric.observationsWithoutCanonicalUnit > 0 &&
      countLabel(metric.observationsWithoutCanonicalUnit, 'source observation'),
  ].filter((part): part is string => part !== false);
  if (missing.length > 0) {
    return `${missing.join(' and ')} withheld because the metric has no canonical unit. A platform admin assigns canonical units through the reviewed canonical-unit plan; there is no in-app setting.`;
  }
  return `${countLabel(metric.otherWithheld, 'result')} withheld; the notes below give each reason.`;
}

export function UnavailableMetricChip({
  metric,
  onRemove,
}: {
  metric: UnavailableMetric;
  onRemove: () => void;
}) {
  return (
    <span
      className="inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-sm border border-dashed pr-1 pl-2 text-xs font-medium whitespace-nowrap text-muted-foreground"
      data-testid="unavailable-metric-chip"
    >
      {metric.name}
      <span className="font-normal">not plotted</span>
      <button
        type="button"
        aria-label={`Remove ${metric.name}`}
        onClick={onRemove}
        className="inline-flex size-[18px] items-center justify-center rounded-[3px] transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      >
        <IconX className="size-3" />
      </button>
    </span>
  );
}

export function UnavailableMetricsNotice({ metrics }: { metrics: readonly UnavailableMetric[] }) {
  if (metrics.length === 0) return null;
  return (
    <ul
      className="space-y-1 rounded-md border px-3 py-2 text-xs text-muted-foreground"
      data-testid="unavailable-metrics-notice"
    >
      {metrics.map((metric) => (
        <li key={metric.code}>
          <span className="font-medium text-foreground">{metric.name}</span> is not plotted:{' '}
          {reason(metric)}
        </li>
      ))}
    </ul>
  );
}
