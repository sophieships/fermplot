import { Link } from '@tanstack/react-router';
import { useId, useState } from 'react';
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
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { type LayoutSplit, type SplitRecovery, useLayoutSplit } from '../hooks/use-layout-split';
import { SPLIT_DUPLICATE_MESSAGE, type SplitPlace, type SplitRow } from '../lib/layout-split';
import { ControllerClockQuestion } from './controller-clock-question';
import { LayoutRefusalAlert } from './layout-review-preview';
import { LayoutReviewQuestion } from './layout-review-question';
import { SplitOutcome } from './layout-review-split-outcome';
import { type SplitPicking, SplitPlaceDialog } from './layout-review-split-place';

const PLACE_KINDS: readonly (readonly [SplitPlace['kind'], string])[] = [
  ['none', 'Not ingested'],
  ['new', 'New run'],
  ['run', 'Existing run'],
  ['unit', 'Planned unit'],
];

function SplitRowCells({
  row,
  problem,
  problemId,
  stem,
  disabled,
  onPlace,
  onPick,
}: {
  row: SplitRow;
  problem: string | null;
  problemId: string;
  stem: string;
  disabled: boolean;
  onPlace: (place: SplitPlace) => void;
  onPick: (kind: SplitPicking['kind']) => void;
}) {
  const { label, place } = row;
  const choose = (kind: SplitPlace['kind']) => {
    if (kind === 'none') onPlace({ kind });
    else if (kind === 'new') onPlace({ kind, name: `${stem} ${label}` });
    else {
      onPlace(kind === 'run' ? { kind, run: null } : { kind, unit: null });
      onPick(kind);
    }
  };
  const chosen =
    place.kind === 'run' ? place.run?.name : place.kind === 'unit' ? place.unit?.label : null;
  return (
    <TableRow>
      <TableCell className="font-mono [overflow-wrap:anywhere]">{label}</TableCell>
      <TableCell className="text-right tabular-nums">{row.rowCount}</TableCell>
      <TableCell className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label={`Destination of ${label}`}
            aria-describedby={problem ? problemId : undefined}
            className={`${designSelectClass} w-40`}
            value={place.kind}
            disabled={disabled}
            onChange={(event) => choose(event.target.value as SplitPlace['kind'])}
          >
            {PLACE_KINDS.map(([kind, text]) => (
              <option key={kind} value={kind}>
                {text}
              </option>
            ))}
          </select>
          {place.kind === 'new' && (
            <Input
              aria-label={`New run name of ${label}`}
              value={place.name}
              disabled={disabled}
              onChange={(event) => onPlace({ kind: 'new', name: event.target.value })}
              className="h-9 w-64"
            />
          )}
          {(place.kind === 'run' || place.kind === 'unit') && (
            <>
              {chosen && <span className="text-sm [overflow-wrap:anywhere]">{chosen}</span>}
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled}
                onClick={() => onPick(place.kind === 'run' ? 'run' : 'unit')}
              >
                {chosen ? 'Change' : place.kind === 'run' ? 'Choose run' : 'Choose planned unit'}
              </Button>
            </>
          )}
        </div>
        {problem && (
          <p id={problemId} className="text-destructive text-xs">
            {problem}
          </p>
        )}
      </TableCell>
    </TableRow>
  );
}

function SplitTable({
  split,
  stem,
  duplicateReasonId,
}: {
  split: LayoutSplit;
  stem: string;
  duplicateReasonId?: string;
}) {
  const id = useId();
  const [picking, setPicking] = useState<SplitPicking | null>(null);
  const { rows, problems, refused, submitting } = split;
  const chosen = rows.filter((row) => row.place.kind !== 'none').length;
  const reason =
    chosen === 0
      ? 'Choose where at least one series goes.'
      : split.prompt
        ? 'Check the instrument clock.'
        : split.questions.some((q) => !split.answers[q.id])
          ? 'Choose a result for each sample.'
          : problems.size > 0 || Object.keys(refused).length > 0
            ? 'Fix the marked rows.'
            : null;
  const shown = submitting || duplicateReasonId ? null : reason;
  return (
    <>
      <div className="flex justify-end">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={submitting || chosen === rows.length}
          onClick={() => split.placeEmpty((label) => `${stem} ${label}`)}
        >
          New run for each empty row
        </Button>
      </div>
      <Table
        aria-label="Series"
        variant="bordered"
        containerClassName="max-h-[36rem] overflow-y-auto"
      >
        <TableHeader className="sticky top-0">
          <TableRow>
            <TableHead>Series</TableHead>
            <TableHead className="text-right">Rows</TableHead>
            <TableHead>Destination</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row, index) => (
            <SplitRowCells
              key={row.label}
              row={row}
              problem={refused[row.label] ?? problems.get(row.label) ?? null}
              problemId={`${id}-${index}`}
              stem={stem}
              disabled={submitting}
              onPlace={(place) => split.place(row.label, place)}
              onPick={(kind) => setPicking({ label: row.label, kind })}
            />
          ))}
        </TableBody>
      </Table>
      {split.questions.map((question) => (
        <LayoutReviewQuestion
          key={question.id}
          question={question}
          answers={split.answers}
          onAnswer={split.answer}
          header={[]}
          spanOf={() => null}
        />
      ))}
      <div className="space-y-2 text-center">
        <Button
          type="button"
          size="lg"
          disabled={submitting || duplicateReasonId !== undefined || reason !== null}
          aria-describedby={duplicateReasonId ?? (shown ? `${id}-reason` : undefined)}
          onClick={() => void split.submit()}
        >
          {submitting ? 'Splitting…' : `Split into ${chosen} run${chosen === 1 ? '' : 's'}`}
        </Button>
        {shown && (
          <p id={`${id}-reason`} className="text-muted-foreground text-sm">
            {shown}
          </p>
        )}
      </div>
      <SplitPlaceDialog
        picking={picking}
        onClose={() => setPicking(null)}
        onChoose={(label, place) => {
          split.place(label, place);
          setPicking(null);
        }}
      />
    </>
  );
}

/** A layout review's split step: one row per series the settled layout finds, then each outcome. */
export function LayoutReviewSplit({
  stagedId,
  stem,
  profile,
  timezone,
  recovery,
  onBack,
}: {
  stagedId: string;
  stem: string;
  profile: LayoutFields;
  timezone: string | null;
  recovery?: SplitRecovery;
  onBack: () => void;
}) {
  const split = useLayoutSplit(stagedId, profile, timezone, recovery);
  const { detail, listing } = split;
  const duplicateReasonId = useId();
  const duplicate =
    split.splitId === null &&
    (split.duplicateRefusal !== null ||
      (detail.data?.duplicate === 'ingested' &&
        (!detail.data.imported_series || !split.rows.length)));
  const source = split.duplicateRefusal ?? detail.data?.ingested_source;
  return (
    <section aria-labelledby="layout-split-heading" className="mt-6 space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h3 id="layout-split-heading" className="flex-1 text-lg font-medium">
          Split into runs
        </h3>
        {split.splitId === null && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={split.submitting}
            onClick={onBack}
          >
            Back to the layout
          </Button>
        )}
      </div>
      {split.splitId !== null ? (
        <SplitOutcome outcome={split.outcome} />
      ) : detail.isError ? (
        <LoadError error={detail.error} onRetry={() => void detail.refetch()} />
      ) : detail.isPending || listing.isPending ? (
        <Skeleton className="h-40 w-full" />
      ) : listing.isError ? (
        <LoadError error={listing.error} onRetry={() => void listing.refetch()} />
      ) : listing.data.refusal ? (
        <LayoutRefusalAlert title="This file cannot be split" refusal={listing.data.refusal} />
      ) : (
        <SplitTable
          split={split}
          stem={stem}
          duplicateReasonId={duplicate ? duplicateReasonId : undefined}
        />
      )}
      {split.prompt && listing.data && (
        <ControllerClockQuestion
          sha256={listing.data.sha256}
          timezone={timezone ?? 'UTC'}
          context={split.prompt}
          busy={split.submitting}
          onReview={split.reviewClock}
          onLeaveOut={onBack}
        />
      )}
      {(duplicate || (split.error && !split.prompt)) && (
        <Alert variant={split.error ? 'error' : 'warning'}>
          <AlertDescription layout={duplicate ? 'stack' : undefined}>
            {split.error && !split.duplicateRefusal && <p>{split.error}</p>}
            {duplicate && (
              <p id={duplicateReasonId}>
                {SPLIT_DUPLICATE_MESSAGE}
                {source && (
                  <>
                    {' '}
                    <Link
                      to="/runs/$id"
                      params={{ id: source.run_id }}
                      search={{ tab: 'mappings' }}
                      hash={`data-source-${source.id}`}
                      className="font-medium underline underline-offset-4 [overflow-wrap:anywhere]"
                    >
                      {source.name}
                    </Link>
                  </>
                )}
                .
              </p>
            )}
          </AlertDescription>
        </Alert>
      )}
    </section>
  );
}
