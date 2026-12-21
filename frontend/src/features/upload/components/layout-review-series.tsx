import { useId } from 'react';
import { Input } from '@/components/ui/input';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { asRecord } from '../lib/layout-answers';
import { SELECT_CLASS } from './upload-read-options';

type Assignment = { choice: string; time?: string };
export type SeriesAssignments = Readonly<Record<number, Assignment>>;

export function seriesReview(layout: LayoutFields, assignments: SeriesAssignments) {
  const columns = Array.isArray(layout.columns) ? layout.columns : [];
  const selected = asRecord(layout.series)?.select;
  const read = asRecord(layout.blocks)?.read;
  const block = Array.isArray(read)
    ? read.map(asRecord).find((item) => !selected || (item?.series ?? item?.marker) === selected)
    : null;
  const find = block?.header ?? asRecord(layout.header)?.find;
  const header = Array.isArray(find) ? find : [];
  const roles = columns.map(asRecord);
  const counts = new Map<string, number>();
  const positions = new Map<string, number[]>();
  const repeated = new Set<string>();
  const times: number[] = [];
  for (const [index, column] of roles.entries()) {
    const name = String(header[index]);
    if (positions.has(name)) repeated.add(name);
    const matching = positions.get(name) ?? [];
    if (column?.role === 'value' || column?.role === 'analyte' || column?.role === 'unread') {
      matching.push(index);
    }
    positions.set(name, matching);
    if (column?.role === 'time') times.push(index);
    const label = column?.series;
    if (typeof label === 'string') counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  const labels = Array.from(counts.keys());
  const fields = roles.flatMap((column, index) => {
    if (column?.role !== 'value' && column?.role !== 'analyte') return [];
    const name = String(header[index]);
    if (!labels.length && !repeated.has(name)) return [];
    return [
      {
        index,
        name: column.role === 'analyte' ? `${name} · ${column.metric}` : name,
        matching: positions.get(name) ?? [],
        time: Number(column.time_column),
      },
    ];
  });
  const assigned = new Map<string, number>();
  const mapped = [...columns];
  let reason = null;
  for (const { index, name } of fields) {
    const { choice, time } = assignments[index] ?? {};
    if (!choice?.trim()) {
      reason = 'Choose the series columns for this file.';
      break;
    }
    const count = (assigned.get(choice) ?? 0) + 1;
    assigned.set(choice, count);
    if (labels.length) {
      mapped[index] = { ...roles[index], series: choice };
    } else {
      if (count > 1) {
        reason = 'Choose a different column for each measurement.';
        break;
      }
      if (times.length > 1 && !time) {
        reason = `Choose a time column for ${name}.`;
        break;
      }
      const target = Number(choice);
      const source = mapped.indexOf(columns[index]);
      mapped[source] = mapped[target];
      mapped[target] = time ? { ...roles[index], time_column: Number(time) } : columns[index];
    }
  }
  if (!reason && labels.length) {
    if (typeof selected === 'string' && !assigned.has(selected)) {
      reason = `Choose the columns for series ${selected}.`;
    } else if (
      assigned.size !== counts.size ||
      labels.some((label) => assigned.has(label) && assigned.get(label) !== counts.get(label))
    ) {
      reason = 'Match each series to its columns once.';
    }
  }
  return {
    layout: reason ? layout : { ...layout, columns: mapped },
    selected,
    reason,
    fields,
    labels,
    times,
    assignments,
  };
}

const FIELD_CLASS = 'grid gap-1 text-sm sm:grid-cols-2 sm:items-center';

export function LayoutReviewSeries({
  review,
  disabled,
  firstColumn,
  onChoose,
}: {
  review: ReturnType<typeof seriesReview>;
  disabled: boolean;
  firstColumn: number | undefined;
  onChoose: (index: number, assignment: Assignment) => void;
}) {
  const id = useId();
  const { labels, selected, fields, times, assignments } = review;
  const column = (index: number) =>
    firstColumn === undefined ? `Table column ${index + 1}` : `Column ${firstColumn + index + 1}`;
  const picker = (positions: number[], value: string, choose: (choice: string) => void) => (
    <select className={SELECT_CLASS} value={value} onChange={(event) => choose(event.target.value)}>
      <option value="" disabled>
        Choose a column
      </option>
      {positions.map((position) => (
        <option key={position} value={position}>
          {column(position)}
        </option>
      ))}
    </select>
  );
  return (
    <fieldset disabled={disabled} className="space-y-2">
      <legend className="text-sm font-medium">
        {typeof selected === 'string' ? `Read series ${selected}` : 'Series columns'}
      </legend>
      <datalist id={id}>
        {labels.map((label) => (
          <option key={label} value={label} />
        ))}
      </datalist>
      {fields.map(({ index, name, matching, time }) => {
        const assignment = assignments[index];
        const choice = assignment?.choice ?? '';
        const choose = (choice: string) => onChoose(index, { choice });
        return labels.length ? (
          <label key={index} className={FIELD_CLASS}>
            <span className="break-words">
              {column(index)} · {name} · Time in {column(time).toLowerCase()}
            </span>
            <Input
              list={id}
              placeholder="Choose or enter a series"
              autoComplete="off"
              value={choice}
              onChange={(event) => choose(event.target.value)}
            />
          </label>
        ) : (
          <div key={index} className="space-y-2">
            <label className={FIELD_CLASS}>
              {name}
              {picker(matching, choice, choose)}
            </label>
            {times.length > 1 && choice && (
              <label className={FIELD_CLASS}>
                Time column for {name}
                {picker(times, assignment.time ?? '', (time) => onChoose(index, { choice, time }))}
              </label>
            )}
          </div>
        );
      })}
    </fieldset>
  );
}
