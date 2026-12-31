import { IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { textareaClass } from '@/lib/textarea-class';
import { cn } from '@/lib/utils';
import { cellError, columns, MAX_RUNS, pasteCells, type SetupRow } from '../lib/setup-rows';

export type PasteError = { index: number; column: number; message: string };

interface Props {
  pasteError: PasteError | null;
  onPasteError: (error: PasteError | null) => void;
  rows: SetupRow[];
  base: SetupRow;
  names: string[];
  many: boolean;
  organism: string | null;
  fixed?: readonly string[];
  vesselNote?: string;
  onChange: (rows: SetupRow[]) => void;
}

export function SetupGrid({
  rows,
  base,
  names,
  many,
  organism,
  fixed,
  vesselNote,
  onChange,
  pasteError,
  onPasteError,
}: Props) {
  const [paste, setPaste] = useState<{
    before: SetupRow[];
    start: number;
    column: number;
    hasHeader: boolean;
    originalLength: number;
  } | null>(null);
  function editRows(next: SetupRow[]) {
    setPaste(null);
    onPasteError(null);
    onChange(next);
  }
  const visible = columns.filter(
    ([key]) => !fixed?.includes(key) && (key !== 'strain' || organism)
  );
  function cell(index: number, column: number) {
    const [key, label] = visible[column];
    const value = rows[index][key];
    const error =
      pasteError?.index === index && pasteError.column === column
        ? pasteError.message
        : cellError(key, rows[index]);
    return (
      <>
        <textarea
          rows={value.split('\n').length > 1 ? 3 : 1}
          className={cn(textareaClass, 'min-h-9 aria-invalid:border-destructive')}
          placeholder={rows[index].pasted?.[key] && !value ? 'Empty' : undefined}
          id={`setup-${index}-${key}`}
          aria-label={many ? `${label}, run ${index + 1}` : label}
          aria-invalid={!!error}
          aria-describedby={error ? `error-${index}-${key}` : undefined}
          value={value}
          onChange={(event) => {
            editRows(
              rows.map((row, i) =>
                i === index
                  ? { ...row, [key]: event.target.value, pasted: { ...row.pasted, [key]: false } }
                  : row
              )
            );
          }}
          onPaste={(event) => {
            const text = event.clipboardData.getData('text/plain');
            if (!text || (!many && (key === 'medium' || key === 'strain'))) return;
            event.preventDefault();
            const replacing = paste && index === paste.start && column === paste.column;
            const originalLength = replacing ? paste.originalLength : rows.length;
            const result = pasteCells(rows, base, index, column, visible, text, many);
            if (typeof result === 'string') {
              onPasteError({ index, column, message: result });
              return;
            }
            if (!many) return editRows(result.rows);
            onPasteError(null);
            setPaste({
              before: rows,
              start: index,
              column,
              hasHeader: result.hasHeader,
              originalLength,
            });
            onChange(result.rows.slice(0, Math.max(originalLength, index + result.count)));
          }}
        />
        {error && (
          <span className="text-destructive text-xs whitespace-normal" id={`error-${index}-${key}`}>
            {error}
          </span>
        )}
      </>
    );
  }
  if (!many)
    return (
      <div className="grid gap-3 sm:grid-cols-3">
        {visible.map(([key, label], i) => (
          <div key={key} className="grid content-start gap-1.5">
            <Label htmlFor={`setup-0-${key}`}>{label}</Label>
            {key === 'agitation_rpm' && vesselNote && <span className="text-xs">{vesselNote}</span>}
            {cell(0, i)}
          </div>
        ))}
      </div>
    );

  return (
    <div className="min-w-0 space-y-2">
      <Table variant="bordered" aria-label="Run settings" containerClassName="max-h-72">
        <TableHeader className="sticky top-0 z-10">
          <TableRow>
            <TableHead>Run name</TableHead>
            {visible.map(([key, label]) => (
              <TableHead key={key}>{label}</TableHead>
            ))}
            <TableHead>
              <span className="sr-only">Remove run</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((_, index) => (
            <TableRow key={index}>
              <TableCell className="min-w-36 max-w-48 whitespace-normal break-words">
                {names[index]}
              </TableCell>
              {visible.map(([key], column) => (
                <TableCell key={key} className="min-w-24 align-top">
                  {cell(index, column)}
                </TableCell>
              ))}
              <TableCell>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={`Remove run ${index + 1}`}
                  disabled={rows.length <= 2}
                  onClick={() => editRows(rows.filter((_, i) => i !== index))}
                >
                  <IconX aria-hidden="true" />
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => editRows([...rows, base])}
          disabled={rows.length >= MAX_RUNS}
        >
          Add run
        </Button>
        {paste && (
          <Button type="button" size="sm" variant="outline" onClick={() => editRows(paste.before)}>
            Undo paste
          </Button>
        )}
        <span className="text-muted-foreground text-xs" role="status">
          {paste?.hasHeader
            ? 'First row used as column headers.'
            : 'Paste Excel cells with or without headers · 2–24 runs'}
        </span>
      </div>
    </div>
  );
}

export function SamplingTimes({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="grid gap-1.5">
      Sampling times
      <textarea
        className={cn(textareaClass, 'min-h-12')}
        rows={2}
        value={value}
        maxLength={2000}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
