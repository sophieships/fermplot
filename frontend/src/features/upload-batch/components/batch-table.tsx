import { memo, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { CommandError, ReasonedButton } from '@/features/upload/components/layout-review-approve';
import {
  type SplitPicking,
  SplitPlaceDialog,
} from '@/features/upload/components/layout-review-split-place';
import type { SplitPlace } from '@/features/upload/lib/layout-split';
import type { StagedSourceFile } from '@/lib/api/endpoints/source-files';
import type { SourceProfileRevision } from '@/lib/api/endpoints/source-profiles';
import { importText } from '@/lib/import-message';
import { BATCH_ROWS_MAX, useBatchPlan } from '../hooks/use-batch-plan';
import { fileStem } from '../lib/batch-rows';
import { BatchControls, ZoneOptions } from './batch-controls';

type Picking = SplitPicking & { id: string };

const KINDS = [
  ['none', 'Not chosen'],
  ['new', 'New run'],
  ['run', 'Existing run'],
  ['unit', 'Planned unit'],
] as const;

const FileRow = memo(function FileRow({
  file,
  place,
  zone,
  problem,
  asked,
  disabled,
  onPlace,
  onZone,
  onPick,
}: {
  file: StagedSourceFile;
  place: SplitPlace;
  zone: string | null;
  problem: string | null;
  asked: boolean;
  disabled: boolean;
  onPlace: (id: string, place: SplitPlace) => void;
  onZone: (id: string, zone: string | null) => void;
  onPick: (picking: Picking) => void;
}) {
  const name = file.original_name;
  const nameCell = <TableCell className="font-mono [overflow-wrap:anywhere]">{name}</TableCell>;
  if (file.duplicate !== null) {
    return (
      <TableRow>
        {nameCell}
        <TableCell colSpan={asked ? 3 : 2}>
          <span className="text-muted-foreground">
            Skipped:{' '}
            {file.duplicate === 'ingested' || file.duplicate === 'staged'
              ? importText(`duplicate_${file.duplicate}`)
              : 'The match is unclear. Check the data library before retrying.'}
          </span>
        </TableCell>
      </TableRow>
    );
  }
  const problemId = `batch-problem-${file.id}`;
  const pick = (kind: Picking['kind']) => onPick({ id: file.id, label: name, kind });
  const choose = (kind: SplitPlace['kind']) => {
    if (kind === 'none') onPlace(file.id, { kind });
    else if (kind === 'new') onPlace(file.id, { kind, name: fileStem(name) });
    else {
      onPlace(file.id, kind === 'run' ? { kind, run: null } : { kind, unit: null });
      pick(kind);
    }
  };
  const chosen =
    place.kind === 'run' ? place.run?.name : place.kind === 'unit' ? place.unit?.label : null;
  return (
    <TableRow>
      {nameCell}
      <TableCell className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label={`Destination of ${name}`}
            aria-describedby={problem ? problemId : undefined}
            className={`${designSelectClass} w-36`}
            value={place.kind}
            disabled={disabled}
            onChange={(event) => choose(event.target.value as SplitPlace['kind'])}
          >
            {KINDS.map(([kind, text]) => (
              <option key={kind} value={kind}>
                {text}
              </option>
            ))}
          </select>
          {(place.kind === 'run' || place.kind === 'unit') && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={disabled}
              aria-label={`${chosen ? 'Change' : 'Choose'} destination of ${name}`}
              onClick={() => pick(place.kind === 'run' ? 'run' : 'unit')}
            >
              {chosen ? 'Change' : 'Choose'}
            </Button>
          )}
        </div>
        {problem && (
          <p id={problemId} className="text-destructive text-xs">
            {problem}
          </p>
        )}
      </TableCell>
      <TableCell className="[overflow-wrap:anywhere]">
        {place.kind === 'new' ? (
          <Input
            aria-label={`Run name of ${name}`}
            value={place.name}
            disabled={disabled}
            onChange={(event) => onPlace(file.id, { kind: 'new', name: event.target.value })}
            className="h-9 w-56"
          />
        ) : (
          chosen
        )}
      </TableCell>
      {asked && (
        <TableCell>
          <select
            aria-label={`Timezone of ${name}`}
            className={`${designSelectClass} w-44`}
            value={zone ?? ''}
            disabled={disabled}
            onChange={(event) => onZone(file.id, event.target.value || null)}
          >
            <option value="">Batch zone</option>
            <ZoneOptions current={zone} />
          </select>
        </TableCell>
      )}
    </TableRow>
  );
});

/** The staged files of one revision, each with its destination and zone, and one ingest action. */
export function BatchTable({
  profileId,
  revision,
  onPlanned,
}: {
  profileId: string;
  revision: SourceProfileRevision;
  onPlanned: (batchId: string) => void;
}) {
  const plan = useBatchPlan(revision, onPlanned);
  const [picking, setPicking] = useState<Picking | null>(null);
  const { listing, rows, problems, refused, planning } = plan;
  if (listing.isPending) return <Skeleton className="h-40" />;
  const loadError = listing.isError && (
    <LoadError error={listing.error} onRetry={() => void listing.refetch()} />
  );
  if (!listing.data) return loadError;
  const asked = plan.zone !== null;
  const sent = rows.filter((row) => row.file.duplicate === null).length;
  return (
    <div className="flex flex-col gap-4">
      {loadError}
      <BatchControls plan={plan} profileId={profileId} disabled={planning} />
      {listing.data.more && (
        <Alert variant="warning">
          <AlertDescription>
            A batch takes {BATCH_ROWS_MAX} files. Ingest these, then plan the rest.
          </AlertDescription>
        </Alert>
      )}
      <Table
        aria-label="Staged files"
        variant="bordered"
        containerClassName="max-h-[40rem] overflow-y-auto"
      >
        <TableHeader className="sticky top-0">
          <TableRow>
            <TableHead>File</TableHead>
            <TableHead>Destination</TableHead>
            <TableHead>Run name</TableHead>
            {asked && <TableHead>Timezone</TableHead>}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map(({ file, place, zone }) => (
            <FileRow
              key={file.id}
              file={file}
              place={place}
              zone={zone}
              problem={refused[file.id] ?? problems.get(file.id) ?? null}
              asked={asked}
              disabled={planning}
              onPlace={plan.place}
              onZone={plan.setRowZone}
              onPick={setPicking}
            />
          ))}
        </TableBody>
      </Table>
      <CommandError error={plan.error} />
      <ReasonedButton
        label={planning ? 'Planning…' : `Ingest ${sent} file${sent === 1 ? '' : 's'}`}
        busy={planning}
        reason={plan.held}
        onClick={() => void plan.submit()}
      />
      <SplitPlaceDialog
        picking={picking}
        study={plan.study}
        onClose={() => setPicking(null)}
        onChoose={(_, place) => {
          if (picking) plan.place(picking.id, place);
          setPicking(null);
        }}
      />
    </div>
  );
}
