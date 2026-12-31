import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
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
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { useRunFactCatalog } from '@/hooks/use-run-fact-catalog';
import {
  type EventConfirmation,
  type EventFile,
  type EventPreview,
  type RunReceipt,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import { getApiErrorMessage } from '@/lib/error-utils';
import { eventSourceLabel } from '@/lib/event-source';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { invalidateRunListings } from '../lib/run-listings';
import { commandRefusal } from '../lib/run-write';

type Columns = EventConfirmation['columns'];
type Change = NonNullable<EventPreview['changes']>[number];
const clocks: [string, Columns['clock']][] = [
  ['Elapsed hours', { kind: 'elapsed', unit: 'h' }],
  ['Elapsed minutes', { kind: 'elapsed', unit: 'min' }],
  ['Elapsed seconds', { kind: 'elapsed', unit: 's' }],
  ['Elapsed days', { kind: 'elapsed', unit: 'd' }],
  ['Elapsed h:mm:ss', { kind: 'elapsed_hms' }],
  ['Excel or ISO date and time', { kind: 'timestamp', format: 'iso8601' }],
  ['Day first (DD/MM/YYYY or DD.MM.YYYY)', { kind: 'timestamp', format: 'day_first' }],
  ['Month first (MM/DD/YYYY or MM.DD.YYYY)', { kind: 'timestamp', format: 'month_first' }],
];
const selectClass = 'h-9 min-w-0 w-full rounded-md border border-input bg-background px-2 text-sm';

function readContent(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error);
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.readAsDataURL(file);
  });
}

function eventText(value: Change['after']) {
  if (!value) return '—';
  const kind = humanizeCode(value.kind);
  const time = value.source.hours == null ? value.instant : `${value.source.hours} h`;
  return [value.label, value.label === kind ? null : kind, time].filter(Boolean).join(' · ');
}

function currentEvent(change: Change) {
  const event = change.existing_inoculation;
  if (!event) return eventText(change.before);
  const time =
    event.source?.hours != null
      ? `${event.source.hours} h`
      : (event.event_ts_utc ?? 'Time unknown');
  return (
    <>
      {event.event_type} · {time}
      <div className="text-muted-foreground">
        {event.source ? eventSourceLabel(event.source) : humanizeCode(event.time_source)}
      </div>
    </>
  );
}

function ReviewTable({ changes }: { changes: Change[] }) {
  return (
    <Table className="max-sm:block">
      <TableHeader className="max-sm:sr-only">
        <TableRow>
          {['Run', 'Row', 'Change', 'Current event', 'From file'].map((name) => (
            <TableHead key={name}>{name}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody className="max-sm:block">
        {changes.map((change) => (
          <TableRow
            className="max-sm:grid max-sm:grid-cols-[1fr_auto]"
            key={change.event_id ?? `new-${change.after?.source.row}`}
          >
            <TableCell className="break-all whitespace-normal">{change.run_name}</TableCell>
            <TableCell>
              <span className="sm:hidden">Row </span>
              {change.after?.source.row ?? change.before?.source.row}
            </TableCell>
            <TableCell className="whitespace-normal max-sm:col-span-2 sm:w-1/3">
              <span className="font-medium capitalize">{change.action}</span>
              {change.keep && <div>{change.keep}</div>}
              {change.affects_calculations && (
                <div className="font-medium text-destructive">
                  {change.existing_inoculation
                    ? 'Adds another inoculation. Some calculations require exactly one.'
                    : 'May affect calculations'}
                </div>
              )}
            </TableCell>
            <TableCell className="break-words whitespace-normal max-sm:col-span-2">
              <span className="sm:hidden">Current event · </span>
              {currentEvent(change)}
            </TableCell>
            <TableCell className="break-words whitespace-normal max-sm:col-span-2">
              <span className="sm:hidden">From file · </span>
              {eventText(change.after)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function EventImportDialog({
  runId,
  onClose,
}: {
  runId: string;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const catalog = useRunFactCatalog('eventKinds');
  const [file, setFile] = useState<File>();
  const [headerRow, setHeaderRow] = useState('1');
  const [sheet, setSheet] = useState('');
  const [sheets, setSheets] = useState<string[]>([]);
  const [header, setHeader] = useState<string[]>([]);
  const [time, setTime] = useState('');
  const [label, setLabel] = useState('');
  const [run, setRun] = useState('');
  const [clockIndex, setClockIndex] = useState('');
  const [timezone, setTimezone] = useState('');
  const [decimal, setDecimal] = useState<Columns['decimal']>('.');
  const [error, setError] = useState('');
  const [reading, setReading] = useState(false);
  const [review, setReview] = useState<{ preview: EventPreview; body: EventConfirmation }>();
  const changes = review?.preview.changes ?? [];
  const skipped = review?.preview.skipped ?? [];
  const affected = changes.filter((c) => !c.keep && c.action !== 'unchanged');
  const removed = affected.filter((c) => c.action === 'gone').length;
  const runIds = new Set(affected.map((c) => c.run_id));
  const command = useReceiptCommand<RunReceipt>({
    invalidate: [...runIds].map((id) => runKeys.detail(scopeKey, id)),
    refusal: commandRefusal('Importing events needs the scientist role.'),
    onReceipt: () => invalidateRunListings(client, scopeKey),
  });
  const busy = reading || command.busy;
  const clock = clockIndex ? clocks[Number(clockIndex)][1] : undefined;
  const mapped = time && label && clock && time !== label && run !== label && run !== time;

  async function preview(kinds?: Record<string, string>) {
    if (!file) return;
    if (file.size > 11 * 1024 * 1024) {
      setError('Choose a file up to 11 MiB. Save a large worksheet as CSV.');
      return;
    }
    setReading(true);
    setError('');
    command.reset();
    try {
      const body: EventFile = {
        filename: file.name,
        content: await readContent(file),
        header_row: Number(headerRow),
        sheet: sheet || null,
        timezone: clock?.kind === 'timestamp' ? timezone.trim() || null : null,
        kinds,
      };
      if (header.length && clock && mapped) {
        body.columns = {
          time: Number(time),
          label: Number(label),
          run: run ? Number(run) : null,
          clock,
          decimal,
        };
      }
      const data = await runsAPI.previewEvents(runId, body);
      if (data.digest && body.columns) {
        setReview({ preview: data, body: { ...body, columns: body.columns, digest: data.digest } });
      } else {
        setSheets(data.sheets);
        setSheet(sheet || data.sheets[0] || '');
        setHeader(data.header);
        setTime('');
        setLabel('');
        setRun('');
      }
    } catch (failure) {
      setError(getApiErrorMessage(failure));
    } finally {
      setReading(false);
    }
  }

  async function confirm() {
    if (
      review &&
      (await command.run(review.body.digest, (key) =>
        runsAPI.importEvents(runId, review.body, key)
      ))
    )
      onClose();
  }

  function column(
    title: string,
    value: string,
    change: (selection: string) => void,
    placeholder = 'Select column'
  ) {
    return (
      <Label className="grid min-w-0">
        {title}
        <select className={selectClass} value={value} onChange={(e) => change(e.target.value)}>
          <option value="">{placeholder}</option>
          {header.map(
            (name, i) =>
              name && (
                <option key={`${i}-${name}`} value={i}>
                  {i + 1} · {name}
                </option>
              )
          )}
        </select>
      </Label>
    );
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="max-h-[90dvh] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-4xl">
        <DialogHeader reserveCloseSpace>
          <DialogTitle>{review ? 'Review events' : 'Import events'}</DialogTitle>
          <DialogDescription className="sr-only">
            Choose a table and check the events before importing.
          </DialogDescription>
        </DialogHeader>
        <div className="min-w-0 overflow-auto p-1">
          {catalog.error && (
            <LoadError error={catalog.error} onRetry={() => void catalog.refetch()} />
          )}
          <fieldset disabled={busy || command.uncertain} className="grid min-w-0 gap-4">
            <div className={review ? 'hidden' : 'grid min-w-0 gap-4'}>
              <div className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr]">
                <Label className="grid min-w-0">
                  CSV or Excel file
                  <Input
                    type="file"
                    accept=".csv,.tsv,.txt,.xlsx"
                    onChange={(e) => {
                      setFile(e.target.files?.[0]);
                      setSheets([]);
                      setSheet('');
                      setHeader([]);
                      setError('');
                    }}
                  />
                </Label>
                {sheets.length > 0 && (
                  <Label className="grid min-w-0">
                    Sheet
                    <select
                      className={selectClass}
                      value={sheet}
                      onChange={(e) => {
                        setSheet(e.target.value);
                        setHeader([]);
                      }}
                    >
                      {sheets.map((name) => (
                        <option key={name}>{name}</option>
                      ))}
                    </select>
                  </Label>
                )}
                <Label className="grid">
                  Header row
                  <Input
                    type="number"
                    min={1}
                    value={headerRow}
                    onChange={(e) => {
                      setHeaderRow(e.target.value);
                      setHeader([]);
                    }}
                  />
                </Label>
              </div>
              {header.length > 0 && (
                <div className="grid gap-3 sm:grid-cols-3">
                  {column('Time column', time, setTime)}
                  {column('Event label', label, setLabel)}
                  {column('Run name', run, setRun, 'This run only')}
                  <Label className="grid">
                    Time format
                    <select
                      className={selectClass}
                      value={clockIndex}
                      onChange={(e) => setClockIndex(e.target.value)}
                    >
                      <option value="">Select format</option>
                      {clocks.map(([name], i) => (
                        <option key={name} value={i}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </Label>
                  {(clock?.kind === 'elapsed' || clock?.kind === 'elapsed_hms') && (
                    <div className="self-center text-sm text-muted-foreground sm:order-last">
                      Hour 0 is the start of the run.
                    </div>
                  )}
                  {clock?.kind === 'timestamp' && (
                    <Label className="grid">
                      Time zone for local times
                      <Input
                        placeholder="Europe/Berlin"
                        value={timezone}
                        onChange={(e) => setTimezone(e.target.value)}
                      />
                    </Label>
                  )}
                  {clock?.kind === 'elapsed' && (
                    <Label className="grid">
                      Decimal separator
                      <select
                        className={selectClass}
                        value={decimal}
                        onChange={(e) => setDecimal(e.target.value === ',' ? ',' : '.')}
                      >
                        <option value=".">Point</option>
                        <option value=",">Comma</option>
                      </select>
                    </Label>
                  )}
                </div>
              )}
            </div>
            {review && (
              <>
                <h3 className="break-all text-sm font-medium">
                  {[file?.name, sheet].filter(Boolean).join(' · ')}
                </h3>
                <div className="grid gap-3 sm:grid-cols-3">
                  {Object.entries(review.preview.kinds ?? {}).map(([name, kind]) => (
                    <Label key={name} className="grid min-w-0 break-words">
                      {name}
                      <select
                        className={selectClass}
                        value={kind}
                        onChange={(e) =>
                          void preview({ ...review.preview.kinds, [name]: e.target.value })
                        }
                      >
                        {catalog.data
                          ?.filter((k) => !k.retired_at)
                          .map((k) => (
                            <option key={k.code} value={k.code}>
                              {k.label}
                            </option>
                          ))}
                      </select>
                    </Label>
                  ))}
                </div>
                {skipped.length > 0 && (
                  <details className="text-sm" open>
                    <summary>{skipped.length} skipped</summary>
                    {skipped.map((r) => (
                      <div key={r.row}>
                        Row {r.row} · {r.reason}
                      </div>
                    ))}
                  </details>
                )}
                <h3 className="text-sm font-medium">
                  {affected.length} {affected.length === 1 ? 'change' : 'changes'} across{' '}
                  {runIds.size} {runIds.size === 1 ? 'run' : 'runs'}
                </h3>
                {removed > 0 && (
                  <div role="alert" className="text-sm text-destructive">
                    Confirming removes {removed} {removed === 1 ? 'event' : 'events'} missing from
                    this file.
                  </div>
                )}
                <ReviewTable changes={changes} />
              </>
            )}
          </fieldset>
          {(error || command.error) && (
            <div role="alert" className="mt-3 text-sm text-destructive">
              {error || command.error}
            </div>
          )}
        </div>
        <DialogFooter>
          {review && (
            <Button
              variant="outline"
              disabled={busy || command.uncertain}
              onClick={() => {
                setReview(undefined);
                command.reset();
                setError('');
              }}
            >
              Edit columns
            </Button>
          )}
          <Button variant="outline" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          {review ? (
            <Button
              disabled={busy || !affected.length || Boolean(error)}
              onClick={() => void confirm()}
            >
              {command.busy ? 'Importing…' : command.uncertain ? 'Retry import' : 'Confirm changes'}
            </Button>
          ) : (
            <Button
              disabled={
                busy ||
                !file ||
                !catalog.data ||
                Number(headerRow) < 1 ||
                (header.length > 0 && !mapped)
              }
              onClick={() => void preview()}
            >
              {reading ? 'Reading…' : header.length ? 'Preview events' : 'Read columns'}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
