'use client';

import { useId, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { TableChoice } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import {
  InspectionChoiceRefusalSchema,
  type SourceFileInspection,
  type SourceFileRefusal,
} from '@/lib/validation/source-files.schema';
import { LayoutRefusalAlert } from './layout-review-preview';

const REFUSAL_TITLES = {
  layout_header_row_out_of_range: 'Header row out of range',
  layout_sheet_not_found: 'Sheet not readable',
} as const;

function choiceRefusal(error: Error | null): { title: string; refusal: SourceFileRefusal } | null {
  if (!isAPIError(error)) return null;
  const parsed = InspectionChoiceRefusalSchema.safeParse(error.body);
  if (!parsed.success) return null;
  const { code, message, ...context } = parsed.data.detail;
  return { title: REFUSAL_TITLES[code], refusal: { code, message, context } };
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
  inspection,
  choice,
  error,
  onChoose,
}: {
  inspection: SourceFileInspection;
  choice: TableChoice;
  error: Error | null;
  onChoose: (target: TableChoice) => void;
}) {
  const { container } = inspection;
  const sheet = container?.kind === 'workbook' ? container.sheet : choice.sheet;
  const refused = choiceRefusal(error);
  return (
    <div className="space-y-4">
      {(container !== null || sheet !== null) && (
        <HeaderRowForm
          key={`${sheet}:${inspection.header_row}`}
          current={inspection.header_row}
          onSubmit={(headerRow) => onChoose({ sheet, headerRow })}
        />
      )}
      {refused && <LayoutRefusalAlert title={refused.title} refusal={refused.refusal} />}
      {error && !refused && (
        <Alert variant="error">
          <AlertDescription>{getApiErrorMessage(error)}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}
