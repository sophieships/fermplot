import { IconDots } from '@tabler/icons-react';
import { useRef, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Label } from '@/components/ui/label';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import type { ReferenceRun } from '@/lib/api/endpoints/experiment-actions';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import type {
  PreparedCell,
  PreparedResponse,
  PreparedRun,
  PreparedStudy,
} from '@/lib/api/endpoints/study-results';
import { countLabel } from '@/lib/count-label';
import { comparisonFormatter } from '@/lib/format-measurement';
import {
  blockLabel,
  cellDisplay,
  FRESHNESS_LABELS,
  factorColumnLabel,
  freshnessDetail,
  jobFailureText,
  SAMPLE_ROLE_LABELS,
  valueChangeDetail,
} from '@/lib/results-display';
import { processStatusMeta } from '@/lib/status';
import type { MatrixSort, MatrixValueFilter } from '@/lib/validation/prepared-study.schema';
import {
  MATRIX_MAX_COLUMNS,
  MATRIX_MAX_PAGE_SIZE,
  MATRIX_MAX_REFERENCES,
  MatrixValueFilterSchema,
} from '@/lib/validation/prepared-study.schema';
import type { MatrixSelection } from '../hooks/use-study-results';
import { designSelectClass } from '../lib/design-utils';
import { type FactorUnitLabels, factorUnitLabel } from '../lib/factor-unit-label';
import { limitComparisons } from '../lib/printed-comparisons';

const PAGE_SIZES = [50, 100, MATRIX_MAX_PAGE_SIZE] as const;

type MatrixCellData = Omit<PreparedCell, 'scalar'> &
  Pick<Parameters<typeof cellDisplay>[0], 'scalar'>;
type MatrixRun = Omit<PreparedRun, 'cells'> & { cells: MatrixCellData[] };

function MatrixCell({
  cell,
  threshold,
  completed,
  updated,
  onHistory,
  historyLabel,
}: {
  cell: MatrixCellData;
  /** The value this column is filtered against. */
  threshold: string | null;
  completed: boolean;
  updated?: boolean;
  onHistory?: () => void;
  historyLabel?: string;
}) {
  const historyTrigger = useRef<HTMLButtonElement>(null);
  const openHistory = useRef(false);
  const display = cellDisplay(
    cell,
    comparisonFormatter(limitComparisons([cell.scalar?.value], { lower: threshold }))
  );
  const freshness = freshnessDetail(cell);
  return (
    <td className="group max-w-56 px-3 py-2 align-top">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono tabular-nums">{display.text}</span>
        {!!cell.non_default_choices?.length && <Badge variant="outline">Non-default choices</Badge>}
        {cell.value_change && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge variant="outline" tabIndex={0} className="min-h-6">
                Changed
              </Badge>
            </TooltipTrigger>
            <TooltipContent className="max-w-72" sideOffset={4}>
              {valueChangeDetail(cell.value_change)}
            </TooltipContent>
          </Tooltip>
        )}
        {cell.freshness !== 'current' && (
          <Badge variant="outline" title={freshness}>
            {Object.hasOwn(FRESHNESS_LABELS, cell.freshness)
              ? FRESHNESS_LABELS[cell.freshness]
              : 'Unknown freshness'}
          </Badge>
        )}
        {completed && cell.refresh?.status === 'running' ? (
          <Badge variant="outline">Recomputing</Badge>
        ) : cell.latest_job && cell.latest_job.state !== 'succeeded' ? (
          <Badge
            variant="outline"
            title={
              cell.latest_job.failure_code
                ? `Latest job ${cell.latest_job.state}: ${jobFailureText(cell.latest_job.failure_code)}`
                : `Latest job ${cell.latest_job.state}`
            }
          >
            {processStatusMeta(cell.latest_job.state).label}
          </Badge>
        ) : null}
        {onHistory && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                ref={historyTrigger}
                type="button"
                variant="ghost"
                size="icon"
                className="ml-auto size-6"
                aria-label={historyLabel}
              >
                <IconDots className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              onCloseAutoFocus={(event) => {
                if (!openHistory.current) return;
                event.preventDefault();
                openHistory.current = false;
                historyTrigger.current?.focus();
                onHistory();
              }}
            >
              <DropdownMenuItem
                onSelect={() => {
                  openHistory.current = true;
                }}
              >
                History & changes
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
      {updated && <span className="sr-only">Updated result · history retained</span>}
      {cell.freshness_reasons.length > 0 && (
        <p className="text-muted-foreground mt-1 text-xs break-words">{freshness}</p>
      )}
      {display.detail && (
        <p className="text-muted-foreground mt-1 text-xs break-words">{display.detail}</p>
      )}
    </td>
  );
}

function RunHeading({ row }: { row: MatrixRun }) {
  const unit = row.unit;
  const context =
    row.membership === 'reference'
      ? `Reference${row.reference_label ? ` · ${row.reference_label}` : ''}${row.reference_removed_at ? ' · removed' : ''}`
      : row.membership !== 'home'
        ? 'Unknown membership'
        : unit
          ? [
              unit.sample_role !== 'treatment' || unit.block_label
                ? Object.hasOwn(SAMPLE_ROLE_LABELS, unit.sample_role)
                  ? SAMPLE_ROLE_LABELS[unit.sample_role]
                  : 'Unknown role'
                : null,
              unit.block_label,
              unit.replicate_group
                ? `${unit.replicate_group} · ${unit.replicate_kind} replicate`
                : unit.replicate_kind !== 'unspecified'
                  ? `${unit.replicate_kind} replicate`
                  : null,
            ]
              .filter(Boolean)
              .join(' · ')
          : 'No planned unit';
  const subtitle = [context, row.archived ? 'archived' : null].filter(Boolean).join(' · ');
  return (
    <th scope="row" className="max-w-56 px-3 py-3 text-left align-top font-medium">
      <span className="block truncate" title={row.name}>
        {row.name}
      </span>
      {subtitle && <span className="text-muted-foreground mt-1 block text-xs">{subtitle}</span>}
    </th>
  );
}

function ColumnHeading({
  label,
  target,
  selection,
  onSort,
  primary = false,
  unitLabel,
}: {
  label: string;
  unitLabel?: string;
  primary?: boolean;
  target: MatrixSort;
  selection: MatrixSelection;
  onSort?: (sort: MatrixSort) => void;
}) {
  const sorted =
    selection.sort?.kind === target.kind &&
    (target.kind === 'factor'
      ? selection.sort.kind === 'factor' &&
        selection.sort.factor_version_id === target.factor_version_id
      : target.kind === 'response'
        ? selection.sort.kind === 'response' && selection.sort.response_id === target.response_id
        : true);
  const direction = sorted && selection.sort?.direction === 'asc' ? 'desc' : 'asc';
  return (
    <th
      scope="col"
      className="max-w-56 px-3 py-2 text-left align-bottom font-medium"
      aria-sort={
        sorted ? (selection.sort?.direction === 'asc' ? 'ascending' : 'descending') : 'none'
      }
    >
      <span className="block truncate" title={label}>
        {label}
        {unitLabel && ` (${unitLabel})`}
        {primary && ' (primary)'}
      </span>
      {onSort && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-1"
          aria-label={`Sort by ${label} ${direction === 'asc' ? 'ascending' : 'descending'}`}
          onClick={() => onSort({ ...target, direction })}
        >
          {sorted ? (selection.sort?.direction === 'asc' ? 'Ascending' : 'Descending') : 'Sort'}
        </Button>
      )}
    </th>
  );
}

export function MatrixControls({
  study,
  selection,
  disabled,
  onChange,
}: {
  study: PreparedStudy | undefined;
  selection: MatrixSelection;
  disabled: boolean;
  onChange: (next: Partial<MatrixSelection>) => void;
}) {
  const sourceKey = `${selection.conditionKind}:${selection.referenceRunIds.join(',')}`;
  const factorColumns = study?.factor_columns;
  const [catalogue, setCatalogue] = useState({
    key: sourceKey,
    columns: factorColumns,
  });
  if (
    study?.selection.condition_kind === selection.conditionKind &&
    (catalogue.key !== sourceKey ||
      (selection.factorVersionIds === null && catalogue.columns !== factorColumns))
  ) {
    setCatalogue({ key: sourceKey, columns: factorColumns });
  }
  const columns = (catalogue.key === sourceKey ? catalogue.columns : undefined) ?? [];
  const chosen =
    selection.factorVersionIds ??
    (study?.factor_columns ?? []).map((column) => column.factor_version_id);
  const [filterTarget, setFilterTarget] = useState('');
  const [operator, setOperator] = useState<MatrixValueFilter['operator']>('gte');
  const [threshold, setThreshold] = useState('');
  const [error, setError] = useState('');
  const targets = [
    ...(study?.factor_columns ?? [])
      .filter((column) => column.kind === 'numeric')
      .map((column) => ({
        value: `factor:${column.factor_version_id}`,
        label: factorColumnLabel(column, columns),
      })),
    ...(study?.responses ?? []).map((response) => ({
      value: `response:${response.id}`,
      label: response.label,
    })),
  ];
  const target = targets.some((entry) => entry.value === filterTarget)
    ? filterTarget
    : (targets[0]?.value ?? '');
  return (
    <div className="space-y-3">
      <fieldset disabled={disabled} className="flex flex-wrap items-end gap-4">
        <legend className="sr-only">Table controls</legend>
        <label className="space-y-1 text-sm">
          Factor source
          <select
            aria-label="Factor source"
            className={designSelectClass}
            value={selection.conditionKind}
            onChange={(event) =>
              onChange({ conditionKind: event.target.value as MatrixSelection['conditionKind'] })
            }
          >
            <option value="planned">Planned</option>
            <option value="recorded">Recorded</option>
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={selection.groupBy === 'treatment'}
            onChange={(event) => onChange({ groupBy: event.target.checked ? 'treatment' : null })}
          />
          Group by treatment
        </label>
        {selection.sort && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onChange({ sort: null })}
          >
            Clear sort
          </Button>
        )}
      </fieldset>
      <fieldset disabled={disabled} className="space-y-2">
        <legend className="text-sm font-medium">Factor columns</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {columns.map((column) => (
            <label key={column.factor_version_id} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={chosen.includes(column.factor_version_id)}
                onChange={(event) =>
                  onChange({
                    factorVersionIds: event.target.checked
                      ? [...chosen, column.factor_version_id]
                      : chosen.filter((id) => id !== column.factor_version_id),
                  })
                }
              />
              {factorColumnLabel(column, columns)}
            </label>
          ))}
          {columns.length === 0 && (
            <p className="text-muted-foreground text-sm">
              No {selection.conditionKind} factor assignments.
            </p>
          )}
        </div>
      </fieldset>
      <form
        className="space-y-2"
        onSubmit={(event) => {
          event.preventDefault();
          const [kind, id] = target.split(':');
          const parsed = MatrixValueFilterSchema.safeParse({
            kind,
            ...(kind === 'factor' ? { factor_version_id: id } : { response_id: id }),
            operator,
            value: threshold,
          });
          if (!parsed.success) {
            setError('Enter a finite decimal threshold (up to 128 characters).');
            return;
          }
          setError('');
          onChange({ valueFilter: parsed.data });
        }}
      >
        <fieldset disabled={disabled || !targets.length} className="flex flex-wrap items-end gap-2">
          <legend className="mb-2 text-sm font-medium">Value filter</legend>
          <label className="space-y-1 text-xs">
            Column
            <select
              aria-label="Filter column"
              className={designSelectClass}
              value={target}
              onChange={(event) => setFilterTarget(event.target.value)}
            >
              {targets.map((entry) => (
                <option key={entry.value} value={entry.value}>
                  {entry.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            Comparison
            <select
              aria-label="Filter comparison"
              className={designSelectClass}
              value={operator}
              onChange={(event) => setOperator(event.target.value as MatrixValueFilter['operator'])}
            >
              {(['lt', 'lte', 'eq', 'gte', 'gt'] as const).map((value, index) => (
                <option key={value} value={value}>
                  {['<', '≤', '=', '≥', '>'][index]}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            Threshold
            <input
              aria-label="Filter threshold"
              className={designSelectClass}
              type="text"
              inputMode="decimal"
              maxLength={128}
              value={threshold}
              onChange={(event) => setThreshold(event.target.value)}
            />
          </label>
          <Button type="submit" variant="outline" size="sm">
            Apply filter
          </Button>
          {selection.valueFilter && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                setError('');
                onChange({ valueFilter: null });
              }}
            >
              Clear filter
            </Button>
          )}
        </fieldset>
        {error && (
          <p role="alert" className="text-destructive text-sm">
            {error}
          </p>
        )}
        {selection.valueFilter && (
          <p role="status" className="text-muted-foreground text-xs">
            Table only:{' '}
            {
              targets.find(
                (entry) =>
                  entry.value ===
                  (selection.valueFilter?.kind === 'factor'
                    ? `factor:${selection.valueFilter.factor_version_id}`
                    : `response:${selection.valueFilter?.response_id}`)
              )?.label
            }{' '}
            {selection.valueFilter.operator} {selection.valueFilter.value}
          </p>
        )}
      </form>
    </div>
  );
}

export function TotalsSummary({ study }: { study: Pick<PreparedStudy, 'totals'> }) {
  return (
    <section aria-label="Cohort totals" className="text-muted-foreground space-y-2 text-sm">
      <p>
        {countLabel(study.totals.home_runs, 'experiment run')},{' '}
        {countLabel(study.totals.references, 'reference')} ·{' '}
        {countLabel(study.totals.active_responses, 'active response')} ·{' '}
        {countLabel(study.totals.unexecuted_units, 'planned unit')} with no execution
      </p>
      {study.totals.groups.length > 0 && (
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          {study.totals.groups.map((group) => (
            <li
              key={`${group.membership}:${group.archived}:${group.sample_role ?? 'unplanned'}:${group.block_label ?? 'unblocked'}`}
            >
              {group.membership === 'reference'
                ? 'Reference'
                : group.membership === 'home'
                  ? 'Experiment'
                  : 'Unknown membership'}
              {group.archived ? ' · archived' : ''} ·{' '}
              {group.sample_role
                ? Object.hasOwn(SAMPLE_ROLE_LABELS, group.sample_role)
                  ? SAMPLE_ROLE_LABELS[group.sample_role]
                  : 'Unknown role'
                : 'No planned unit'}{' '}
              · {blockLabel(group.block_label)}: {group.count}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function MatrixColumnChooser({
  definitions,
  selection,
  disabled,
  onChange,
}: {
  definitions: readonly ResponseDefinition[];
  selection: MatrixSelection;
  disabled: boolean;
  onChange: (responseIds: string[]) => void;
}) {
  const chosen = selection.responseIds;
  return (
    <fieldset className="space-y-2" disabled={disabled}>
      <legend className="text-sm font-medium">Response columns</legend>
      <ul className="flex flex-wrap gap-x-4 gap-y-2">
        {definitions.map((definition) => {
          const checked = chosen.includes(definition.id);
          return (
            <li key={definition.id}>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={
                    disabled ||
                    (checked && chosen.length === 1) ||
                    (!checked && chosen.length >= MATRIX_MAX_COLUMNS)
                  }
                  onChange={(event) =>
                    onChange(
                      event.target.checked
                        ? [...chosen, definition.id]
                        : chosen.filter((id) => id !== definition.id)
                    )
                  }
                />
                <span className="max-w-48 truncate" title={definition.label}>
                  {definition.label}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}

export function MatrixReferenceChooser({
  references,
  selection,
  disabled,
  onChange,
}: {
  references: readonly ReferenceRun[];
  selection: MatrixSelection;
  disabled: boolean;
  onChange: (runIds: string[]) => void;
}) {
  const chosen = selection.referenceRunIds;
  if (!references.length) return null;
  return (
    <fieldset className="space-y-2" disabled={disabled}>
      <legend className="text-sm font-medium">
        Include reference runs ({chosen.length} of maximum {MATRIX_MAX_REFERENCES})
      </legend>
      <ul className="flex flex-wrap gap-x-4 gap-y-2">
        {references.map((reference) => {
          const checked = chosen.includes(reference.run_id);
          return (
            <li key={reference.id}>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={disabled || (!checked && chosen.length >= MATRIX_MAX_REFERENCES)}
                  onChange={(event) =>
                    onChange(
                      event.target.checked
                        ? [...chosen, reference.run_id]
                        : chosen.filter((id) => id !== reference.run_id)
                    )
                  }
                />
                <span
                  className="max-w-48 truncate"
                  title={`${reference.label} · ${reference.run_name}`}
                >
                  {reference.label} · {reference.run_name}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}

export function MatrixTable({
  study,
  selection,
  completed = false,
  label = 'Response results',
  factorUnits = {},
  selectedRunIds = [],
  onSort,
  onSelectRun,
  onHistory,
  updatedCells,
}: {
  study: Pick<
    PreparedStudy,
    'responses' | 'treatment_groups' | 'over_capacity' | 'factor_columns'
  > & { rows: MatrixRun[] };
  selection: MatrixSelection;
  completed?: boolean;
  factorUnits?: FactorUnitLabels;
  label?: string;
  selectedRunIds?: readonly string[];
  onSort?: (sort: MatrixSort) => void;
  onSelectRun?: (runId: string, selected: boolean) => void;
  onHistory?: (row: MatrixRun, response: PreparedResponse) => void;
  updatedCells?: ReadonlySet<string>;
}) {
  const filter = selection.valueFilter;
  const sections = study.treatment_groups?.length
    ? study.treatment_groups.map((group) => ({
        id: group.id,
        group,
        rows: study.rows.filter((row) => group.run_ids.includes(row.id)),
      }))
    : [{ id: 'ungrouped', group: null, rows: study.rows }];
  const cells = (row: MatrixRun) =>
    study.responses.map((response) => ({
      response,
      cell: row.cells.find((entry) => entry.response_id === response.id),
    }));
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={label}
      tabIndex={0}
    >
      <table className="w-full min-w-[720px] text-left text-sm">
        <caption className="sr-only">
          Runs by response, with each retained outcome, its freshness and its latest job
        </caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {onSelectRun && (
              <th scope="col" className="px-3 py-2 font-medium">
                Select
              </th>
            )}
            {(
              [
                { kind: 'run_name', label: 'Run' },
                { kind: 'sample_role', label: 'Sample role' },
                { kind: 'block', label: 'Block' },
              ] as const
            ).map((column) => (
              <ColumnHeading
                key={column.kind}
                label={column.label}
                target={{ kind: column.kind, direction: 'asc' }}
                selection={selection}
                onSort={!study.over_capacity ? onSort : undefined}
              />
            ))}
            {(study.factor_columns ?? []).map((column) => (
              <ColumnHeading
                key={column.factor_version_id}
                label={factorColumnLabel(column, study.factor_columns ?? [])}
                unitLabel={
                  column.kind === 'numeric' ? factorUnitLabel(column, factorUnits) : undefined
                }
                target={{
                  kind: 'factor',
                  factor_version_id: column.factor_version_id,
                  direction: 'asc',
                }}
                selection={selection}
                onSort={!study.over_capacity ? onSort : undefined}
              />
            ))}
            {study.responses.map((response) => (
              <ColumnHeading
                key={response.id}
                label={response.label}
                primary={response.is_primary}
                target={{ kind: 'response', response_id: response.id, direction: 'asc' }}
                selection={selection}
                onSort={onSort && !study.over_capacity ? onSort : undefined}
              />
            ))}
          </tr>
        </thead>
        {sections.map(({ id, group, rows }) => (
          <tbody key={id} data-treatment-id={group?.id} className="divide-y">
            {group && (
              <tr className="bg-muted/40">
                <th
                  scope="rowgroup"
                  colSpan={
                    3 +
                    study.responses.length +
                    (study.factor_columns?.length ?? 0) +
                    (onSelectRun ? 1 : 0)
                  }
                  className="px-3 py-2 text-left text-xs font-medium"
                >
                  Treatment
                  {rows[0]?.unit?.replicate_group ? ` · ${rows[0].unit.replicate_group}` : ''}
                  {rows[0]?.unit?.block_label ? ` · ${rows[0].unit.block_label}` : ''} ·{' '}
                  {countLabel(group.total_runs, 'run')}
                  {group.continued_before ? ' · continued from previous page' : ''}
                  {group.continued_after ? ' · continues on next page' : ''}
                </th>
              </tr>
            )}
            {rows.map((row) => (
              <tr key={row.id}>
                {onSelectRun && (
                  <td className="px-3 py-3 align-top">
                    <input
                      type="checkbox"
                      aria-label={`Select run ${row.name}`}
                      checked={selectedRunIds.includes(row.id)}
                      onChange={(event) => onSelectRun(row.id, event.target.checked)}
                    />
                  </td>
                )}
                <RunHeading row={row} />
                <td className="px-3 py-3 align-top">
                  {row.unit
                    ? Object.hasOwn(SAMPLE_ROLE_LABELS, row.unit.sample_role)
                      ? SAMPLE_ROLE_LABELS[row.unit.sample_role]
                      : 'Unknown role'
                    : '—'}
                </td>
                <td className="px-3 py-3 align-top">{row.unit?.block_label ?? '—'}</td>
                {(study.factor_columns ?? []).map((column) => {
                  const condition = row.unit?.conditions.find(
                    (entry) =>
                      entry.factor_version_id === column.factor_version_id &&
                      entry.kind === selection.conditionKind
                  );
                  return (
                    <td
                      key={column.factor_version_id}
                      className="px-3 py-3 align-top font-mono tabular-nums"
                    >
                      {condition?.value_numeric ?? condition?.value_categorical ?? '—'}
                    </td>
                  );
                })}
                {cells(row).map(({ response, cell }) =>
                  cell ? (
                    <MatrixCell
                      key={response.id}
                      cell={cell}
                      threshold={
                        filter?.kind === 'response' && filter.response_id === response.id
                          ? filter.value
                          : null
                      }
                      completed={completed}
                      updated={updatedCells?.has(`${row.id}:${response.id}`)}
                      onHistory={onHistory ? () => onHistory(row, response) : undefined}
                      historyLabel={`History and changes for ${row.name}, ${response.label}`}
                    />
                  ) : (
                    <td key={response.id} className="text-muted-foreground px-3 py-3 align-top">
                      No value
                    </td>
                  )
                )}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>
  );
}

export function MatrixPageControls({
  study,
  selection,
  disabled,
  onChange,
}: {
  study: PreparedStudy;
  selection: MatrixSelection;
  disabled: boolean;
  onChange: (next: Partial<MatrixSelection>) => void;
}) {
  const matching = study.filtered_runs ?? study.totals.runs;
  const pages = Math.max(1, Math.ceil(matching / selection.limit));
  const page = Math.floor(selection.offset / selection.limit) + 1;
  return (
    <nav aria-label="Matrix pages" className="flex flex-wrap items-center gap-3">
      <div className="flex items-center gap-2">
        <Label htmlFor="matrix-page-size" size="sm">
          Runs per page
        </Label>
        <select
          id="matrix-page-size"
          className={`${designSelectClass} w-auto`}
          value={selection.limit}
          disabled={disabled}
          onChange={(event) => onChange({ limit: Number(event.target.value), offset: 0 })}
        >
          {PAGE_SIZES.map((size) => (
            <option key={size} value={size}>
              {size}
            </option>
          ))}
        </select>
      </div>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled || selection.offset === 0}
        onClick={() => onChange({ offset: Math.max(0, selection.offset - selection.limit) })}
      >
        Previous
      </Button>
      <span className="text-muted-foreground text-xs">
        Page {page} of {pages} ·{' '}
        {study.filter_coverage
          ? `${countLabel(study.rows.length, 'run')} shown`
          : `${study.rows.length} of ${countLabel(matching, 'run')} shown`}
        {!study.filter_coverage &&
        study.filtered_runs != null &&
        study.filtered_runs !== study.totals.runs
          ? ` · ${countLabel(study.totals.runs, 'run')} in total`
          : ''}
      </span>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled || selection.offset + selection.limit >= matching}
        onClick={() => onChange({ offset: selection.offset + selection.limit })}
      >
        Next
      </Button>
    </nav>
  );
}

export function CohortRefusal({ study }: { study: PreparedStudy }) {
  if (study.cohort_complete && !study.over_capacity) return null;
  return (
    <Alert variant="error">
      <AlertDescription>
        <p>
          This experiment has too many runs to sort by value or act on all of them at once. Narrow
          the selection to do either.
        </p>
        <p className="mt-2">
          {countLabel(study.totals.home_runs, 'experiment run')} and{' '}
          {countLabel(study.totals.references, 'reference')} in total; the rows below are one page
          of them.
        </p>
      </AlertDescription>
    </Alert>
  );
}
