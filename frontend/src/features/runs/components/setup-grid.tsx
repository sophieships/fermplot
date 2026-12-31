import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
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
  onChange: (rows: SetupRow[]) => void;
}

export function SetupGrid({
  rows,
  base,
  names,
  many,
  organism,
  onChange,
  pasteError,
  onPasteError,
}: Props) {
  const visible = columns.filter(([key]) => key !== 'strain' || organism);
  function cell(index: number, column: number) {
    const [key, label] = visible[column];
    const value = rows[index][key];
    const error =
      pasteError?.index === index && pasteError.column === column
        ? pasteError.message
        : cellError(key, value);
    return (
      <>
        <Input
          id={`setup-${index}-${key}`}
          aria-label={many ? `${label}, run ${index + 1}` : label}
          aria-invalid={!!error}
          aria-describedby={error ? `error-${index}-${key}` : undefined}
          value={value}
          onChange={(event) => {
            onPasteError(null);
            onChange(
              rows.map((row, i) => (i === index ? { ...row, [key]: event.target.value } : row))
            );
          }}
          onPaste={(event) => {
            const text = event.clipboardData.getData('text/plain');
            if (!many || !/[\r\n\t]/.test(text)) return;
            event.preventDefault();
            const result = pasteCells(rows, base, index, column, visible, text);
            if (typeof result === 'string') {
              onPasteError({ index, column, message: result });
              return;
            }
            onPasteError(null);
            onChange(result);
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
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => onChange([...rows, base])}
          disabled={rows.length >= MAX_RUNS}
        >
          Add run
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          onClick={() => {
            if (pasteError?.index === rows.length - 1) onPasteError(null);
            onChange(rows.slice(0, -1));
          }}
          disabled={rows.length <= 2}
        >
          Remove last
        </Button>
        <span className="text-muted-foreground text-xs">
          Paste Excel cells without headers · 2–24 runs
        </span>
      </div>
    </div>
  );
}
