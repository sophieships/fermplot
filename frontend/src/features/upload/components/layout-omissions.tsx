import type { SourceFilePreview } from '@/lib/api/endpoints/source-files';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { asRecord } from '../lib/layout-answers';

export function LayoutOmissions({
  file,
  fields,
  accounting,
}: {
  file: string;
  fields: LayoutFields;
  accounting: SourceFilePreview['accounting'] | undefined;
}) {
  const headers = fields['header.find'];
  if (!Array.isArray(headers)) return null;
  const across = fields['header.across'];
  const pairs = fields['quality.pairs'];
  const used = new Set(
    Array.isArray(pairs)
      ? pairs.flatMap((pair: unknown) => (Array.isArray(pair) ? [pair[1]] : []))
      : []
  );
  for (const value of Object.values(fields)) {
    const role = asRecord(value);
    if (role?.role === 'series_key' && Array.isArray(role.parts)) {
      for (const part of role.parts) used.add(part);
    }
  }
  for (const value of Object.values(fields)) {
    const time = asRecord(asRecord(value)?.time);
    if (typeof time?.clock_column === 'number') used.add(time.clock_column);
  }
  const excluded = headers.flatMap((name, position) => {
    if (used.has(position)) return [];
    const column = asRecord(fields[`columns.${position}`]);
    if (column?.role !== 'unread' && column?.role !== 'identifier') return [];
    const location =
      typeof across === 'number'
        ? `Row ${across + position + 1}`
        : `Column ${(accounting?.first_column ?? 0) + position + 1}`;
    const reason =
      column.role === 'identifier'
        ? 'identifier check only'
        : column.reason === 'setpoint'
          ? 'setpoint'
          : column.reason === 'constant'
            ? 'constant label'
            : column.reason === 'comment'
              ? 'comment'
              : column.reason === 'text'
                ? 'text or identifier'
                : 'excluded by layout';
    return [
      <li key={position}>
        {location} · {String(name) || 'Unnamed'} · {reason}
      </li>,
    ];
  });
  if (!excluded.length) return null;
  const start = accounting && (accounting.units_row ?? accounting.header_row) + 1;
  return (
    <section aria-label="Left out of readings" className="space-y-1 text-sm">
      <h4 className="break-words font-medium">
        Left out of readings ({excluded.length}) · {file}
        {accounting?.sheet && ` · ${accounting.sheet}`}
        {accounting &&
          !accounting.rows_outside_block &&
          typeof across !== 'number' &&
          ` · rows ${start}–${accounting.total_rows}`}
      </h4>
      <ul className="max-h-36 overflow-auto text-muted-foreground">{excluded}</ul>
    </section>
  );
}
