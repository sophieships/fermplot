import { useId } from 'react';
import { Input } from '@/components/ui/input';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { asRecord } from '../lib/layout-answers';
import { SELECT_CLASS } from './upload-read-options';

type Assignments = Readonly<Record<number, string>>;

export function seriesReview(layout: LayoutFields, assignments: Assignments) {
  const columns = Array.isArray(layout.columns) ? layout.columns : [];
  const find = asRecord(layout.header)?.find;
  const header = Array.isArray(find) ? find : [];
  const roles = columns.map(asRecord);
  const counts = new Map<string, number>();
  const positions = new Map<string, number[]>();
  for (const [index, column] of roles.entries()) {
    const name = String(header[index]);
    const matching = positions.get(name) ?? [];
    matching.push(index);
    positions.set(name, matching);
    const label = column?.series;
    if (typeof label === 'string') counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  const labels = Array.from(counts.keys());
  const fields = roles.flatMap((column, index) => {
    if (column?.role !== 'value') return [];
    const name = String(header[index]);
    const matching = positions.get(name) ?? [];
    if (!labels.length && matching.length < 2) return [];
    return [{ index, name, matching, time: Number(column.time_column) }];
  });
  const selected = asRecord(layout.series)?.select;
  const assigned = new Map<string, number>();
  const mapped = [...columns];
  let reason = null;
  for (const { index } of fields) {
    const choice = assignments[index];
    if (!choice?.trim()) {
      reason = 'Choose the series columns for this file.';
      break;
    }
    if (labels.length) {
      assigned.set(choice, (assigned.get(choice) ?? 0) + 1);
      mapped[index] = { ...roles[index], series: choice };
    } else {
      const target = Number(choice);
      [mapped[index], mapped[target]] = [columns[target], columns[index]];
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
    assignments,
  };
}

export function LayoutReviewSeries({
  review,
  disabled,
  firstColumn,
  onChoose,
}: {
  review: ReturnType<typeof seriesReview>;
  disabled: boolean;
  firstColumn: number | undefined;
  onChoose: (index: number, choice: string) => void;
}) {
  const id = useId();
  const { labels, selected, fields, assignments } = review;
  const column = (index: number) =>
    firstColumn === undefined ? `Table column ${index + 1}` : `Column ${firstColumn + index + 1}`;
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
      {fields.map(({ index, name, matching, time }) => (
        <label key={index} className="grid gap-1 text-sm sm:grid-cols-2 sm:items-center">
          {labels.length ? (
            <>
              <span className="break-words">
                {column(index)} · {name} · Time in {column(time).toLowerCase()}
              </span>
              <Input
                list={id}
                placeholder="Choose or enter a series"
                autoComplete="off"
                value={assignments[index] ?? ''}
                onChange={(event) => onChoose(index, event.target.value)}
              />
            </>
          ) : (
            <>
              {name}
              <select
                className={SELECT_CLASS}
                value={assignments[index] ?? ''}
                onChange={(event) => onChoose(index, event.target.value)}
              >
                <option value="" disabled>
                  Choose a column
                </option>
                {matching.map((position) => (
                  <option key={position} value={position}>
                    {column(position)}
                  </option>
                ))}
              </select>
            </>
          )}
        </label>
      ))}
    </fieldset>
  );
}
