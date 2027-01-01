import { useId, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type {
  SourceFileInspection,
  SourceFileRefusal,
  WorkbookSheet,
  WorkbookTable,
} from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { importText } from '@/lib/import-message';
import { cn } from '@/lib/utils';
import { InspectionChoiceRefusalSchema } from '@/lib/validation/source-files.schema';
import type { useLayoutReview } from '../hooks/use-layout-review';
import { LayoutRefusalAlert } from './layout-review-preview';

type Review = ReturnType<typeof useLayoutReview>;

const REFUSAL_TITLES = {
  layout_header_row_out_of_range: 'Header row out of range',
  layout_sheet_not_found: 'Sheet not readable',
} as const;

const UNLIKELY: Readonly<Record<NonNullable<WorkbookSheet['unlikely']>, string>> = {
  name: 'Unlikely by name',
  text: 'Mostly text',
  empty: 'Empty',
  unreadable: 'Unreadable',
};

function choiceRefusal(error: Error | null): { title: string; refusal: SourceFileRefusal } | null {
  if (!isAPIError(error)) return null;
  const parsed = InspectionChoiceRefusalSchema.safeParse(error.body);
  if (!parsed.success) return null;
  const { code, message, ...context } = parsed.data.detail;
  return { title: REFUSAL_TITLES[code], refusal: { code, message, context } };
}

function unchoosable(sheet: WorkbookSheet): string | null {
  if (sheet.kind === 'chart') return 'A chart sheet holds no cells.';
  if (sheet.kind === 'other') return 'This sheet holds no cells.';
  if (sheet.kind === 'worksheet')
    return sheet.refusal ? importText(sheet.refusal.code, sheet.refusal.message) : null;
  return 'This sheet type cannot be selected.';
}

function sheetMarks(sheet: WorkbookSheet, group: number | undefined): string[] {
  return [
    sheet.hidden ? 'Hidden' : null,
    sheet.kind === 'chart' ? 'Chart' : null,
    sheet.unlikely
      ? Object.hasOwn(UNLIKELY, sheet.unlikely)
        ? UNLIKELY[sheet.unlikely]
        : 'Unknown sheet status'
      : null,
    group === undefined ? null : `Layout ${group + 1}`,
  ].filter((mark) => mark !== null);
}

export function tableSpan(table: WorkbookTable): string {
  return `${table.first_column}${table.header_row}:${table.last_column}${table.last_row}`;
}

function tableFacts(table: WorkbookTable): string {
  return [
    table.timed ? 'Times' : 'No times',
    table.header_rows === 2 ? 'Two header rows' : null,
    table.units_row ? 'Units row' : null,
  ]
    .filter((fact) => fact !== null)
    .join(' · ');
}

interface TableEntry {
  sheet: string;
  table: WorkbookTable;
}

function tableEntries(
  inspection: SourceFileInspection,
  sheet: string | null,
  question: Review['tableQuestion']
): TableEntry[] {
  const tablesOf = (name: string) => inspection.sheets.find((one) => one.name === name)?.tables;
  const own = sheet === null ? [] : (tablesOf(sheet) ?? []).map((table) => ({ sheet, table }));
  const elsewhere = (question?.options ?? []).flatMap(({ table: at }) => {
    if (!at || at.sheet === null || at.sheet === sheet) return [];
    const table = tablesOf(at.sheet)?.find((one) => one.header_row === at.header_row);
    return table ? [{ sheet: at.sheet, table }] : [];
  });
  return [...own, ...elsewhere];
}

function SheetPicker({
  inspection,
  selected,
  onChoose,
}: {
  inspection: SourceFileInspection;
  selected: string | null;
  onChoose: (sheet: string) => void;
}) {
  const id = useId();
  const groups = new Map(
    inspection.groups.flatMap((names, group) => names.map((name) => [name, group] as const))
  );
  return (
    <fieldset className="space-y-1.5">
      <legend className="text-sm font-medium">Sheet</legend>
      <div className="flex flex-wrap gap-2">
        {inspection.sheets.map((sheet, position) => {
          const reason = unchoosable(sheet);
          const reasonId = `${id}-${position}`;
          const checked = sheet.name === selected;
          return (
            <div key={sheet.name}>
              <label
                className={cn(
                  'flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm',
                  checked && 'border-primary bg-primary/5',
                  reason !== null && 'text-muted-foreground'
                )}
              >
                <input
                  type="radio"
                  name={`${id}-sheet`}
                  checked={checked}
                  disabled={reason !== null}
                  aria-describedby={reason === null ? undefined : reasonId}
                  onChange={() => onChoose(sheet.name)}
                  className="accent-primary"
                />
                <span>{sheet.name}</span>
                {sheetMarks(sheet, groups.get(sheet.name)).map((mark) => (
                  <Badge key={mark} variant="outline">
                    {mark}
                  </Badge>
                ))}
              </label>
              {reason !== null && (
                <p id={reasonId} className="text-muted-foreground mt-1 max-w-xs text-xs">
                  {reason}
                </p>
              )}
            </div>
          );
        })}
      </div>
    </fieldset>
  );
}

function HeaderRowForm({
  current,
  onSubmit,
}: {
  current: number | null;
  onSubmit: (row: number) => void;
}) {
  const id = useId();
  const [value, setValue] = useState(current === null ? '' : String(current));
  const row = Number(value);
  const valid = Number.isInteger(row) && row >= 1 && row !== current;
  return (
    <form
      className="flex items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) onSubmit(row);
      }}
    >
      <div className="space-y-1.5">
        <Label htmlFor={id}>Header row</Label>
        <Input
          id={id}
          type="number"
          min={1}
          step={1}
          value={value}
          onChange={(event) => setValue(event.target.value)}
          className="w-24"
        />
      </div>
      <Button type="submit" variant="outline" disabled={!valid}>
        Apply
      </Button>
    </form>
  );
}

/** Where the draft reads the file from, and the controls that inspect it again from elsewhere. */
export function LayoutReviewTable({
  review,
  inspection,
  requireSheet,
}: {
  requireSheet: boolean;
  review: Review;
  inspection: SourceFileInspection;
}) {
  const id = useId();
  const { container } = inspection;
  const { choosing, unknownContainer } = review;
  const sheet =
    unknownContainer || requireSheet
      ? null
      : container?.kind === 'workbook'
        ? container.sheet
        : review.choice.sheet;
  const entries =
    unknownContainer ||
    requireSheet ||
    inspection.proposal?.fields['header.unnamed'] ||
    typeof inspection.proposal?.fields['header.across'] === 'number'
      ? []
      : tableEntries(inspection, sheet, review.tableQuestion);
  const refused = choiceRefusal(review.choiceError);
  const isChosen = (entry: TableEntry) =>
    choosing
      ? choosing.sheet === entry.sheet && choosing.headerRow === entry.table.header_row
      : review.tableConfirmed &&
        entry.sheet === sheet &&
        entry.table.header_row === inspection.header_row;
  return (
    <div className="space-y-4" aria-busy={choosing !== null}>
      {inspection.sheets.length > 0 && (
        <SheetPicker
          inspection={inspection}
          selected={unknownContainer ? null : (choosing?.sheet ?? sheet)}
          onChoose={(name) => review.choose({ sheet: name, headerRow: null })}
        />
      )}
      {unknownContainer && (
        <Alert>
          <AlertDescription>Unknown file container type</AlertDescription>
        </Alert>
      )}
      {entries.length > 0 && (
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">Table</legend>
          {entries.map((entry) => (
            <label
              key={`${entry.sheet}:${entry.table.header_row}`}
              className="flex items-start gap-2 text-sm"
            >
              <input
                type="radio"
                name={`${id}-table`}
                checked={isChosen(entry)}
                onChange={() => review.chooseTable(entry.sheet, entry.table.header_row)}
                className="accent-primary mt-1"
              />
              <span>
                {entry.table.title && <span>{entry.table.title} · </span>}
                <span className="font-mono">
                  {entry.sheet === sheet
                    ? tableSpan(entry.table)
                    : `${entry.sheet} ${tableSpan(entry.table)}`}
                </span>
                <span className="text-muted-foreground block text-xs">
                  {tableFacts(entry.table)}
                  {review.tableConfirmed &&
                    !isChosen(entry) &&
                    entry.table.title &&
                    ' · Not imported'}
                </span>
              </span>
            </label>
          ))}
        </fieldset>
      )}
      {(container?.kind === 'delimited' || sheet !== null) && (
        <HeaderRowForm
          key={`${sheet}:${inspection.header_row}`}
          current={inspection.header_row}
          onSubmit={(headerRow) =>
            review.choose({ sheet: choosing ? choosing.sheet : sheet, headerRow })
          }
        />
      )}
      {refused && <LayoutRefusalAlert title={refused.title} refusal={refused.refusal} />}
      {review.choiceError && !refused && (
        <LoadError error={review.choiceError} onRetry={review.retryChoice} />
      )}
    </div>
  );
}
