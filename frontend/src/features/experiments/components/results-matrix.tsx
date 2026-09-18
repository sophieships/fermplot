'use client';

import { useRef } from 'react';
import { IconDots } from '@tabler/icons-react';
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import type {
  PreparedCell,
  PreparedResponse,
  PreparedRun,
  PreparedStudy,
} from '@/lib/validation/prepared-study.schema';
import {
  MATRIX_MAX_COLUMNS,
  MATRIX_MAX_PAGE_SIZE,
  MATRIX_MAX_REFERENCES,
} from '@/lib/validation/prepared-study.schema';
import type { ResponseDefinition } from '@/lib/validation/experiment-responses.schema';
import type { ReferenceRun } from '@/lib/validation/experiment-actions.schema';
import { designSelectClass } from '../lib/design-utils';
import type { MatrixSelection } from '../hooks/use-study-results';
import {
  cellDisplay,
  freshnessDetail,
  FRESHNESS_LABELS,
  JOB_STATE_LABELS,
  SAMPLE_ROLE_LABELS,
  blockLabel,
} from '../lib/results-display';

const PAGE_SIZES = [50, 100, MATRIX_MAX_PAGE_SIZE] as const;

function Badge({ text, title }: { text: string; title?: string }) {
  return (
    <span className="rounded border px-1.5 py-0.5 text-xs whitespace-nowrap" title={title}>
      {text}
    </span>
  );
}

function MatrixCell({
  cell,
  updated,
  onHistory,
  historyLabel,
}: {
  cell: PreparedCell;
  updated?: boolean;
  onHistory?: () => void;
  historyLabel?: string;
}) {
  const historyTrigger = useRef<HTMLButtonElement>(null);
  const openHistory = useRef(false);
  const display = cellDisplay(cell);
  const freshness = freshnessDetail(cell);
  return (
    <td className="group max-w-56 px-3 py-2 align-top">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono tabular-nums">{display.text}</span>
        {cell.freshness !== 'current' && (
          <Badge text={FRESHNESS_LABELS[cell.freshness]} title={freshness} />
        )}
        {cell.latest_job && cell.latest_job.state !== 'succeeded' && (
          <Badge
            text={JOB_STATE_LABELS[cell.latest_job.state]}
            title={
              cell.latest_job.failure_code
                ? `Latest job ${cell.latest_job.state}: ${cell.latest_job.failure_code}`
                : `Latest job ${cell.latest_job.state}`
            }
          />
        )}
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

function RunHeading({ row }: { row: PreparedRun }) {
  const unit = row.unit;
  const context =
    row.membership === 'reference'
      ? `Reference${row.reference_label ? ` · ${row.reference_label}` : ''}${row.reference_removed_at ? ' · removed' : ''}`
      : unit
        ? [
            unit.sample_role !== 'treatment' || unit.block_label
              ? SAMPLE_ROLE_LABELS[unit.sample_role]
              : null,
            unit.block_label,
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
  response,
  selection,
  onSort,
}: {
  response: PreparedResponse;
  selection: MatrixSelection;
  onSort?: (responseId: string) => void;
}) {
  const sorted = selection.sortResponseId === response.id;
  return (
    <th
      scope="col"
      className="max-w-56 px-3 py-2 text-left align-bottom font-medium"
      aria-sort={sorted ? (selection.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
    >
      <span className="block truncate" title={response.label}>
        {response.label}
        {response.is_primary && ' (primary)'}
      </span>
      {onSort && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="mt-1"
          aria-label={`Sort by ${response.label} ${sorted && selection.direction === 'asc' ? 'descending' : 'ascending'}`}
          onClick={() => onSort(response.id)}
        >
          {sorted ? (selection.direction === 'asc' ? 'Ascending' : 'Descending') : 'Sort'}
        </Button>
      )}
    </th>
  );
}

export function TotalsSummary({ study }: { study: PreparedStudy }) {
  return (
    <section aria-label="Cohort totals" className="text-muted-foreground space-y-2 text-sm">
      <p>
        {study.totals.home_runs} study runs, {study.totals.references} references,{' '}
        {study.totals.runs} in scope · {study.totals.active_responses} active responses ·{' '}
        {study.totals.unexecuted_units} planned units with no execution
      </p>
      {study.totals.groups.length > 0 && (
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          {study.totals.groups.map((group) => (
            <li
              key={`${group.membership}:${group.archived}:${group.sample_role ?? 'unplanned'}:${group.block_label ?? 'unblocked'}`}
            >
              {group.membership === 'reference' ? 'Reference' : 'Study'}
              {group.archived ? ' · archived' : ''} ·{' '}
              {group.sample_role ? SAMPLE_ROLE_LABELS[group.sample_role] : 'No planned unit'} ·{' '}
              {blockLabel(group.block_label)}: {group.count}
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
                  disabled={disabled || (!checked && chosen.length >= MATRIX_MAX_COLUMNS)}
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
      <legend
        className="text-sm font-medium"
        title="References are evidence, not study members, and do not rank."
      >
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
  label = 'Response results',
  selectedRunIds = [],
  onSort,
  onSelectRun,
  onHistory,
  updatedCells,
}: {
  study: PreparedStudy;
  selection: MatrixSelection;
  label?: string;
  selectedRunIds?: readonly string[];
  onSort?: (responseId: string) => void;
  onSelectRun?: (runId: string, selected: boolean) => void;
  onHistory?: (row: PreparedRun, response: PreparedResponse) => void;
  updatedCells?: ReadonlySet<string>;
}) {
  const cells = (row: PreparedRun) =>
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
            <th scope="col" className="px-3 py-2 font-medium">
              Run
            </th>
            {study.responses.map((response) => (
              <ColumnHeading
                key={response.id}
                response={response}
                selection={selection}
                onSort={onSort && !study.over_capacity ? onSort : undefined}
              />
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {study.rows.map((row) => (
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
              {cells(row).map(({ response, cell }) =>
                cell ? (
                  <MatrixCell
                    key={response.id}
                    cell={cell}
                    updated={updatedCells?.has(`${row.id}:${response.id}`)}
                    onHistory={onHistory ? () => onHistory(row, response) : undefined}
                    historyLabel={`History and changes for ${row.name}, ${response.label}`}
                  />
                ) : (
                  <td key={response.id} className="text-muted-foreground px-3 py-3 align-top">
                    No cell returned
                  </td>
                )
              )}
            </tr>
          ))}
        </tbody>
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
  const pages = Math.max(1, Math.ceil(study.totals.runs / selection.limit));
  const page = Math.floor(selection.offset / selection.limit) + 1;
  return (
    <nav aria-label="Matrix pages" className="flex flex-wrap items-center gap-3">
      <div className="flex items-center gap-2">
        <Label htmlFor="matrix-page-size" className="text-xs">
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
        Page {page} of {pages} · {study.rows.length} of {study.totals.runs} runs shown
      </span>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled || selection.offset + selection.limit >= study.totals.runs}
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
          This study exceeds the prepared cohort capacity. The server returns a bounded page of run
          identities and refuses value sorting and complete-cohort operations until the selection is
          narrowed.
        </p>
        <p className="mt-2">
          {study.totals.home_runs} study runs and {study.totals.references} references are in scope;
          the rows below are a bounded page, not the whole cohort.
        </p>
      </AlertDescription>
    </Alert>
  );
}
