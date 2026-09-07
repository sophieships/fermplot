'use client';

import { useMemo, useState } from 'react';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  PlateFormatSchema,
  SCREENING_MAX_MAPPED_METRICS,
  ScreeningModeSchema,
  ScreeningQualitySchema,
} from '@/lib/validation/screening.schema';
import { SCREENING_MODE_LABEL, SCREENING_MODE_MEANING } from '../lib/screening-import';
import {
  type ColumnDraft,
  type MappingDraft,
  requiredColumns,
  reservedColumns,
} from '../lib/mapping-draft';
import { mappableHeaders, type ScreeningFileRead } from '../lib/screening-file';
import { useScreeningMetrics, useScreeningUnits } from '../hooks/use-screening-catalog';

const selectClass =
  'border-input bg-background focus-visible:ring-ring h-9 w-full rounded-md border px-2 text-sm focus-visible:ring-2 disabled:opacity-60';

function ColumnRow({
  header,
  draft,
  disabled,
  metrics,
  units,
  onChange,
}: {
  header: string;
  draft: ColumnDraft | undefined;
  disabled: boolean;
  metrics: readonly { id: string; code: string; display_name: string }[];
  units: readonly { id: string; symbol: string; name: string }[];
  onChange: (next: ColumnDraft | null) => void;
}) {
  const [selectedMetric, setSelectedMetric] = useState<(typeof metrics)[number] | null>(null);
  const options = selectedMetric && !metrics.some((metric) => metric.id === selectedMetric.id)
    ? [selectedMetric, ...metrics]
    : metrics;
  const id = `screening-column-${header}`;
  return (
    <tr className="border-b last:border-b-0">
      <th scope="row" className="px-3 py-2 text-left font-mono text-xs font-normal">
        {header}
      </th>
      <td className="px-3 py-2">
        <Label htmlFor={id} className="sr-only">{`Metric for ${header}`}</Label>
        <select
          id={id}
          className={selectClass}
          disabled={disabled}
          value={draft?.metricId ?? ''}
          onChange={(event) => {
            setSelectedMetric(options.find((metric) => metric.id === event.target.value) ?? null);
            onChange(
              event.target.value === ''
                ? null
                : { column: header, metricId: event.target.value, unitId: draft?.unitId ?? '' }
            );
          }}
        >
          <option value="">Not imported</option>
          {options.map((metric) => (
            <option key={metric.id} value={metric.id}>
              {metric.display_name} ({metric.code})
            </option>
          ))}
        </select>
      </td>
      <td className="px-3 py-2">
        <Label htmlFor={`${id}-unit`} className="sr-only">{`Source unit for ${header}`}</Label>
        <select
          id={`${id}-unit`}
          className={selectClass}
          disabled={disabled || !draft}
          value={draft?.unitId ?? ''}
          onChange={(event) =>
            draft && onChange({ ...draft, unitId: event.target.value })
          }
        >
          <option value="">Canonical unit of the metric</option>
          {units.map((unit) => (
            <option key={unit.id} value={unit.id}>
              {unit.symbol} · {unit.name}
            </option>
          ))}
        </select>
      </td>
    </tr>
  );
}

/**
 * The reviewed decisions that turn these bytes into a manifest. Nothing here is inferred from
 * the file: the mode, the plate format and every mapped unit are chosen and shown back.
 */
export function ScreeningMappingForm({
  draft,
  file,
  read,
  disabled,
  onDraftChange,
  onFileChange,
}: {
  draft: MappingDraft;
  file: File | null;
  read: ScreeningFileRead | null;
  disabled: boolean;
  onDraftChange: (next: MappingDraft) => void;
  onFileChange: (file: File | null) => void;
}) {
  const [search, setSearch] = useState('');
  const metrics = useScreeningMetrics(search, !disabled);
  const units = useScreeningUnits(!disabled);
  const headers = useMemo(
    () => (read && draft.mode !== '' ? mappableHeaders(read, reservedColumns(draft.mode)) : []),
    [draft.mode, read]
  );
  const structural = draft.mode === '' ? [] : requiredColumns(draft.mode);
  const mapped = draft.columns.filter((column) => column.metricId !== '');
  function setColumn(header: string, next: ColumnDraft | null) {
    const rest = draft.columns.filter((column) => column.column !== header);
    onDraftChange({ ...draft, columns: next ? [...rest, next] : rest });
  }
  return (
    <div className="space-y-5">
      <fieldset className="space-y-2" disabled={disabled}>
        <legend className="text-sm font-medium">What one row of this file declares</legend>
        {ScreeningModeSchema.options.map((mode) => (
          <label key={mode} className="flex items-start gap-2 text-sm">
            <input
              type="radio"
              name="screening-mode"
              className="mt-1"
              value={mode}
              checked={draft.mode === mode}
              onChange={() => onDraftChange({ ...draft, mode, columns: [] })}
            />
            <span>
              <span className="font-medium">{SCREENING_MODE_LABEL[mode]}</span>
              <span className="text-muted-foreground block">{SCREENING_MODE_MEANING[mode]}</span>
            </span>
          </label>
        ))}
      </fieldset>

      <fieldset className="space-y-2" disabled={disabled}>
        <legend className="text-sm font-medium">Plate format</legend>
        <div className="flex gap-4">
          {PlateFormatSchema.options.map((format) => (
            <label key={format} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="screening-plate-format"
                value={format}
                checked={draft.plateFormat === format}
                onChange={() => onDraftChange({ ...draft, plateFormat: format })}
              />
              <span>{format} wells</span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="space-y-1">
        <Label htmlFor="screening-file">Plate file (CSV)</Label>
        <input
          id="screening-file"
          type="file"
          accept=".csv,text/csv"
          disabled={disabled}
          className="block w-full text-sm"
          onChange={(event) => onFileChange(event.target.files?.[0] ?? null)}
        />
        {file && (
          <p className="text-muted-foreground text-xs">
            <span className="font-mono">{file.name}</span> ·{' '}
            <span className="font-mono tabular-nums">{file.size.toLocaleString('en-GB')}</span>{' '}
            bytes
          </p>
        )}
      </div>

      {read && draft.mode !== '' && (
        <div className="space-y-2">
          <h3 className="text-sm font-medium">Columns</h3>
          <p className="text-muted-foreground text-sm" data-testid="structural-columns">
            The parser owns {structural.join(', ')} in this mode; a mapping cannot claim one.
            Every other column stays as text on the row unless it is mapped to a metric.
          </p>
          <div className="space-y-1">
            <Label htmlFor="screening-metric-search">Search metrics</Label>
            <Input
              id="screening-metric-search"
              value={search}
              maxLength={200}
              disabled={disabled}
              onChange={(event) => setSearch(event.target.value)}
            />
          </div>
          {metrics.data && (
            <p className="text-muted-foreground text-sm" role="status">
              Showing {metrics.data.metrics.length} of {metrics.data.total} matching metrics.
              {metrics.data.total > metrics.data.metrics.length &&
                ' Narrow your search to find metrics beyond these results.'}
            </p>
          )}
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full min-w-[36rem] text-sm">
              <caption className="text-muted-foreground px-3 py-2 text-left text-xs">
                Source column, the metric it records and the unit its numbers are written in. At
                most {SCREENING_MAX_MAPPED_METRICS} columns; {mapped.length} mapped.
              </caption>
              <thead>
                <tr className="border-b text-left">
                  <th scope="col" className="px-3 py-2 font-medium">
                    Source column
                  </th>
                  <th scope="col" className="px-3 py-2 font-medium">
                    Metric
                  </th>
                  <th scope="col" className="px-3 py-2 font-medium">
                    Source unit
                  </th>
                </tr>
              </thead>
              <tbody>
                {headers.map((header) => (
                  <ColumnRow
                    key={header}
                    header={header}
                    metrics={metrics.data?.metrics ?? []}
                    units={units.data ?? []}
                    disabled={disabled}
                    draft={draft.columns.find((column) => column.column === header)}
                    onChange={(next) => setColumn(header, next)}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-3">
        <div className="space-y-1">
          <Label htmlFor="screening-timezone">Timezone for naive timestamps</Label>
          <Input
            id="screening-timezone"
            value={draft.timezone}
            maxLength={64}
            disabled={disabled}
            placeholder="Europe/London"
            onChange={(event) => onDraftChange({ ...draft, timezone: event.target.value })}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="screening-method">Method</Label>
          <Input
            id="screening-method"
            value={draft.method}
            maxLength={100}
            disabled={disabled}
            onChange={(event) => onDraftChange({ ...draft, method: event.target.value })}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="screening-quality">Quality of the rows this import writes</Label>
          <select
            id="screening-quality"
            className={selectClass}
            disabled={disabled}
            value={draft.quality}
            onChange={(event) =>
              onDraftChange({
                ...draft,
                quality: ScreeningQualitySchema.parse(event.target.value),
              })
            }
          >
            {ScreeningQualitySchema.options.map((quality) => (
              <option key={quality} value={quality}>
                {quality}
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );
}

export function MappingReview({
  draft,
  metricNames,
  unitNames,
}: {
  draft: MappingDraft;
  metricNames: Record<string, string>;
  unitNames: Record<string, string>;
}) {
  const mapped = draft.columns.filter((column) => column.metricId !== '');
  return (
    <div className="overflow-x-auto rounded-md border" data-testid="mapping-review">
      <table className="w-full min-w-[32rem] text-sm">
        <caption className="text-muted-foreground px-3 py-2 text-left text-xs">
          The mapping this preview was taken under.
        </caption>
        <thead>
          <tr className="border-b text-left">
            <th scope="col" className="px-3 py-2 font-medium">
              Source column
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Metric
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Source unit
            </th>
          </tr>
        </thead>
        <tbody>
          {mapped.map((column) => (
            <tr key={column.column} className="border-b last:border-b-0">
              <th scope="row" className="px-3 py-2 text-left font-mono text-xs font-normal">
                {column.column}
              </th>
              <td className="px-3 py-2">{metricNames[column.metricId] ?? column.metricId}</td>
              <td className="px-3 py-2">
                {column.unitId
                  ? (unitNames[column.unitId] ?? column.unitId)
                  : 'canonical unit of the metric'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-muted-foreground px-3 py-2 text-xs">
        Method: {draft.method.trim() || 'not declared'} · Quality: {draft.quality} · Timezone for
        naive timestamps: {draft.timezone.trim() || 'not declared'}
      </p>
    </div>
  );
}
