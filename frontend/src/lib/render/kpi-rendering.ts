import { countLabel } from '@/lib/count-label';
import { formatMeasurement, formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { blockLabel, SAMPLE_ROLE_LABELS } from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import {
  type KpiPayload,
  type KpiStatistic,
  kpiHasResult,
} from '@/lib/validation/artifacts.schema';
import type { RenderFact, RenderKpi, RenderNotice, RenderTable } from './artifact-rendering';
import { blockedStatus, cautionStatus, neutralStatus } from './render-status';

export const KPI_STATISTIC_LABELS: Record<KpiStatistic, string> = {
  run_count: 'Run count',
  minimum: 'Minimum',
  median: 'Median',
  maximum: 'Maximum',
  mean: 'Mean',
  eligible_count: 'Eligible runs',
  candidate_count: 'Candidate runs',
  below_range_count: 'Runs below range',
  within_range_count: 'Runs within range',
  above_range_count: 'Runs above range',
};

/** Counts are plain integers; only the descriptive statistics carry the response's unit. */
const COUNTING_STATISTICS: readonly KpiStatistic[] = [
  'run_count',
  'eligible_count',
  'candidate_count',
  'below_range_count',
  'within_range_count',
  'above_range_count',
];

function kpiScope(payload: KpiPayload): string {
  const block = payload.all_blocks ? 'all blocks' : 'unblocked runs';
  return [
    payload.response_label,
    payload.block_label === null ? block : `block ${payload.block_label}`,
    payload.sample_role === null ? 'all roles' : SAMPLE_ROLE_LABELS[payload.sample_role],
  ].join(' - ');
}

function contributorLabel(contributor: KpiPayload['contributors'][number]): string {
  return contributor.run_label ?? contributor.run_id;
}

export function kpiUnit(payload: Pick<KpiPayload, 'statistic' | 'unit_symbol'>) {
  return COUNTING_STATISTICS.includes(payload.statistic)
    ? null
    : formatUnitSymbol(payload.unit_symbol);
}

export function kpiValue(payload: KpiPayload): RenderKpi {
  const unit = kpiUnit(payload);
  const format = (value: number | null) =>
    value === null
      ? NO_VALUE
      : unit === null
        ? formatMeasurementValue(value)
        : formatMeasurement(value, unit);
  const showExtrema = payload.statistic === 'maximum' || payload.statistic === 'minimum';
  const treatments = payload.treatments?.map((row) => ({
    key: JSON.stringify(row.levels),
    label: row.levels.map(({ factor_name, level }) => `${factor_name} ${level}`).join(' · '),
    text: format(row.value),
    eligibleCount: row.eligible_count,
    runLabels: showExtrema
      ? payload.contributors
          .filter(
            (contributor) =>
              row.run_ids.includes(contributor.run_id) && contributor.value === row.value
          )
          .map(contributorLabel)
      : [],
  }));
  return {
    value: payload.value,
    text: format(payload.value),
    treatments,
    runLabels: showExtrema
      ? payload.contributors
          .filter((contributor) => contributor.value === payload.value)
          .map(contributorLabel)
      : [],
    unitSymbol: unit,
    statistic: KPI_STATISTIC_LABELS[payload.statistic],
    scope: kpiScope(payload),
    status: !kpiHasResult(payload)
      ? blockedStatus('No eligible result', 'no run contributed an eligible scalar')
      : neutralStatus(
          'Computed',
          `${payload.eligible_count} of ${countLabel(payload.candidate_count, 'run')}`
        ),
  };
}

export function kpiContributorTable(payload: KpiPayload): RenderTable {
  const unit = formatUnitSymbol(payload.unit_symbol);
  return {
    caption: `Contributing runs: ${KPI_STATISTIC_LABELS[payload.statistic]}`,
    columns: [
      { key: 'run', label: 'Run', unit: null, numeric: false },
      { key: 'value', label: 'Retained scalar', unit, numeric: true },
    ],
    rows: payload.contributors.map((contributor) => ({
      key: contributor.analysis_result_id,
      cells: [
        {
          text: contributorLabel(contributor),
          value: null,
          detail:
            contributor.sample_role === undefined
              ? null
              : contributor.sample_role === null
                ? 'No planned unit'
                : `${SAMPLE_ROLE_LABELS[contributor.sample_role]} - ${blockLabel(contributor.block_label ?? null)}`,
          status: null,
          provenance: [
            { label: 'Execution', value: contributor.analysis_run_id },
            { label: 'Result', value: contributor.analysis_result_id },
            { label: 'Input manifest', value: contributor.input_manifest_id },
          ],
        },
        {
          text: formatMeasurementValue(contributor.value),
          value: contributor.value,
          resultId: contributor.analysis_result_id,
          detail: null,
          status: null,
        },
      ],
    })),
  };
}

export function kpiFacts(payload: KpiPayload): RenderFact[] {
  const exclusions = Object.entries(payload.exclusions)
    .map(([reason, count]) => `${humanizeCode(reason)}: ${count}`)
    .join('; ');
  return [
    { label: 'Response', value: payload.response_label },
    { label: 'Objective', value: humanizeCode(payload.objective) },
    { label: 'Statistic', value: KPI_STATISTIC_LABELS[payload.statistic] },
    { label: 'Scope', value: kpiScope(payload) },
    { label: 'Unit', value: formatUnitSymbol(payload.unit_symbol) ?? 'none' },
    {
      label: 'Denominators',
      value: `${payload.eligible_count} eligible of ${payload.candidate_count} candidates`,
    },
    { label: 'Exclusions', value: exclusions || 'none' },
  ];
}

export function kpiNotices(payload: KpiPayload): RenderNotice[] {
  const notices: RenderNotice[] = [];
  if (!kpiHasResult(payload) || payload.eligible_count === 0) {
    notices.push({
      code: 'no_eligible_result',
      status: blockedStatus('No eligible result'),
      message: 'No run in the declared scope contributed an eligible scalar.',
    });
  }
  if (payload.eligible_count < payload.candidate_count) {
    notices.push({
      code: 'excluded_candidates',
      status: cautionStatus('Excluded'),
      message: `${payload.candidate_count - payload.eligible_count} of ${payload.candidate_count} candidate runs were excluded from this statistic.`,
    });
  }
  return notices;
}
