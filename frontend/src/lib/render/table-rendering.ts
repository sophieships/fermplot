import { NO_VALUE } from '@/lib/format-measurement';
import {
  blockLabel,
  cellDisplay,
  freshnessDetail,
  matrixEmptyMessage,
  matrixFilterCoverageText,
  matrixFilterExclusionReason,
  SAMPLE_ROLE_LABELS,
} from '@/lib/results-display';
import type { ResponseTablePayload } from '@/lib/validation/artifacts.schema';
import type {
  PreparedCell,
  PreparedRun,
  PreparedStudy,
} from '@/lib/validation/prepared-study.schema';
import type {
  RenderCell,
  RenderFact,
  RenderNotice,
  RenderStatus,
  RenderTable,
} from './artifact-rendering';
import { blockedStatus, cautionStatus, neutralStatus } from './render-status';

function cellStatus(cell: PreparedCell): RenderStatus {
  const detail = freshnessDetail(cell);
  if (cell.freshness === 'current') return neutralStatus('Current', detail);
  if (cell.freshness === 'stale') return cautionStatus('Stale', detail);
  if (cell.freshness === 'uncomputed') return cautionStatus('Not computed', detail);
  return blockedStatus('Unavailable', detail);
}

function membershipLabel(membership: PreparedRun['membership']): string {
  return membership === 'reference' ? 'Reference' : 'Experiment run';
}

function runHeading(row: PreparedRun): RenderCell {
  const unit = row.unit;
  const parts = [
    membershipLabel(row.membership),
    row.archived ? 'archived' : null,
    unit ? SAMPLE_ROLE_LABELS[unit.sample_role] : 'No planned unit',
    unit ? blockLabel(unit.block_label) : null,
    row.reference_label,
  ].filter((part): part is string => Boolean(part));
  return { text: row.name, value: null, detail: parts.join(' - '), status: null };
}

function responseCell(
  row: PreparedRun,
  responseId: string,
  filter: PreparedStudy['selection']['value_filter']
): RenderCell {
  const cell = row.cells.find((entry) => entry.response_id === responseId);
  if (!cell) {
    return {
      text: NO_VALUE,
      value: null,
      detail: 'this response was not prepared for this run',
      status: cautionStatus('Missing', 'this response was not prepared for this run'),
    };
  }
  const display = cellDisplay(cell, filter);
  return {
    text: display.text,
    value: cell.scalar?.outcome === 'value' ? cell.scalar.value : null,
    resultId: cell.analysis_result_id ?? undefined,
    detail: display.detail,
    status: cellStatus(cell),
  };
}

export function matrixTable(payload: ResponseTablePayload): RenderTable {
  const matrix = payload.matrix;
  return {
    caption: `${matrix.experiment_name} response matrix`,
    columns: [
      { key: 'run', label: 'Run', unit: null, numeric: false },
      ...(matrix.factor_columns ?? []).map((column) => ({
        key: column.factor_version_id,
        label:
          matrix.selection.condition_kind === 'recorded'
            ? `${column.factor_name} (recorded)`
            : column.factor_name,
        unit: null,
        numeric: column.kind === 'numeric',
      })),
      ...matrix.responses.map((response) => ({
        key: response.id,
        label: response.label,
        unit: null,
        numeric: true,
      })),
    ],
    rows: matrix.rows.map((row) => ({
      key: row.id,
      cells: [
        runHeading(row),
        ...(matrix.factor_columns ?? []).map((column): RenderCell => {
          const condition = row.unit?.conditions.find(
            (entry) =>
              entry.factor_version_id === column.factor_version_id &&
              entry.kind === matrix.selection.condition_kind
          );
          return {
            text: condition?.value_numeric ?? condition?.value_categorical ?? NO_VALUE,
            value: null,
            detail: null,
            status: null,
          };
        }),
        ...matrix.responses.map((response) =>
          responseCell(row, response.id, matrix.selection.value_filter)
        ),
      ],
    })),
  };
}

export function matrixExclusionTable(matrix: PreparedStudy): RenderTable | null {
  const exclusions = matrix.filter_coverage?.exclusions;
  if (!exclusions?.length) return null;
  return {
    caption: 'Runs not evaluable',
    columns: [
      { key: 'run', label: 'Run', unit: null, numeric: false },
      { key: 'reason', label: 'Reason', unit: null, numeric: false },
    ],
    rows: exclusions.map(({ run_id, run_name, reason }) => ({
      key: run_id,
      cells: [
        { text: run_name, value: null, detail: null, status: null },
        {
          text: matrixFilterExclusionReason(reason, matrix),
          value: null,
          detail: null,
          status: null,
        },
      ],
    })),
  };
}

export interface MatrixCoverage {
  withValue: number;
  total: number;
}

/** How many of the page's cells carry a value; read once and shared by facts and notices. */
export function matrixCoverage(matrix: PreparedStudy): MatrixCoverage {
  let withValue = 0;
  let total = 0;
  for (const row of matrix.rows) {
    for (const response of matrix.responses) {
      total += 1;
      const cell = row.cells.find((entry) => entry.response_id === response.id);
      if (cell?.scalar?.outcome === 'value') withValue += 1;
    }
  }
  return { withValue, total };
}

export function matrixFacts(payload: ResponseTablePayload, counts: MatrixCoverage): RenderFact[] {
  const matrix = payload.matrix;
  const responseLabels = new Map(matrix.responses.map((response) => [response.id, response.label]));
  return [
    { label: 'Experiment', value: matrix.experiment_name },
    { label: 'Approved plan', value: matrix.active_plan_id ? 'registered' : 'none registered' },
    {
      label: 'Cohort',
      value: `${matrix.totals.home_runs} experiment runs, ${matrix.totals.references} references, ${matrix.totals.unexecuted_units} planned units without an execution`,
    },
    {
      label: 'Groups',
      value:
        matrix.totals.groups
          .map(
            (group) =>
              `${membershipLabel(group.membership)}/${group.sample_role ?? 'unassigned'}/${blockLabel(group.block_label)}: ${group.count}`
          )
          .join('; ') || NO_VALUE,
    },
    {
      label: 'Page',
      value: `offset ${matrix.selection.offset}, limit ${matrix.selection.limit}, ${matrix.rows.length} rows of ${matrix.filtered_runs ?? matrix.totals.runs}${matrix.filtered_runs != null ? ` matching (${matrix.totals.runs} in scope)` : ''}`,
    },
    ...(matrix.filter_coverage
      ? [
          {
            label: 'Table filter',
            value: matrixFilterCoverageText(matrix.filtered_runs ?? 0, matrix.filter_coverage),
          },
        ]
      : []),
    { label: 'Coverage', value: `${counts.withValue} of ${counts.total} cells carry a value` },
    {
      label: 'Response specifications',
      value: matrix.specs
        .map((spec) => `${responseLabels.get(spec.response_id) ?? 'Response'} v${spec.version}`)
        .join(', '),
    },
  ];
}

export function matrixNotices(
  payload: ResponseTablePayload,
  counts: MatrixCoverage
): RenderNotice[] {
  const matrix = payload.matrix;
  const notices: RenderNotice[] = [];
  if (matrix.rows.length === 0) {
    notices.push({
      code: 'no_rows',
      status: blockedStatus('Empty'),
      message: matrixEmptyMessage(matrix),
    });
  }
  if (!matrix.cohort_complete) {
    notices.push({
      code: 'cohort_incomplete',
      status: cautionStatus('Partial cohort'),
      message: 'This page does not carry the whole resolved cohort.',
    });
  }
  if (matrix.over_capacity) {
    notices.push({
      code: 'over_capacity',
      status: cautionStatus('Over capacity'),
      message: 'The selection exceeded the prepared-matrix capacity and was truncated.',
    });
  }
  if (counts.withValue < counts.total) {
    notices.push({
      code: 'missing_cells',
      status: cautionStatus('Missing cells'),
      message: `${counts.total - counts.withValue} of ${counts.total} cells carry no value; each cell states its own reason.`,
    });
  }
  return notices;
}
