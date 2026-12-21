import { useId, useLayoutEffect, useRef, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { effectsModelLabels } from '@/lib/choice-display';
import { countLabel } from '@/lib/count-label';
import { textareaClass } from '@/lib/textarea-class';
import type {
  DesignReview,
  PlannerAdoption,
  ReviewEvidence,
  SizedEvidence,
} from '../hooks/use-planner-adoption';
import { plannedChange, plannerTermLabel } from '../lib/planner-draft';
import { mixedComparison } from '../lib/planner-mixed';
import {
  plannerBlock,
  plannerProbability,
  proposalLabel,
  SheetSettings,
} from './design-planner-table';
import { CountRanges, policyLabels, SizedSheet, SizingQuestion } from './design-sizing-evidence';

type FixedEvidence = Exclude<ReviewEvidence, SizedEvidence>;

function score({ mixed, metrics }: FixedEvidence['proposal']) {
  return mixed
    ? { ...mixed.intact, columns: mixed.columns, power: mixed.intact.target_pointwise_power }
    : metrics;
}

export function ReviewButton({
  adoption,
  review,
}: {
  adoption: PlannerAdoption;
  review: DesignReview;
}) {
  const { dismiss } = adoption;
  // The dialog is outside the comparison so a lost receipt can be recovered after a refresh.
  useLayoutEffect(() => dismiss, [dismiss]);
  if (adoption.pending && !adoption.open) {
    return (
      <span className="text-xs">
        Select “Recover adoption” above before reviewing another design.
      </span>
    );
  }
  if (!('policy' in review)) {
    const fit = score(review.proposal);
    if (!fit || fit.rank !== fit.columns) {
      return (
        <span className="text-xs text-muted-foreground">
          Adoption requires a scored design with full rank.
        </span>
      );
    }
  }
  return (
    <Button
      type="button"
      size="sm"
      disabled={adoption.busy || !!adoption.pending}
      onClick={(event) => adoption.begin(review, event.currentTarget)}
    >
      Review adoption
      {'policy' in review && <span className="sr-only"> · {policyLabels[review.policy]}</span>}
    </Button>
  );
}

export function decisionLabel(
  evidence: Pick<FixedEvidence, 'proposal'> | Pick<SizedEvidence, 'proposal' | 'policy'>
) {
  return 'policy' in evidence
    ? `${proposalLabel(evidence.proposal.layout.family)} · ${policyLabels[evidence.policy]}`
    : proposalLabel(evidence.proposal.key);
}

function ComparisonEvidence({ request, proposal, columns, responseLabel }: FixedEvidence) {
  const fit = score(proposal)!;
  const { categorical } = request;
  const target = proposal.mixed
    ? mixedComparison(proposal.mixed.comparisons[0], columns)
    : plannerTermLabel(request.term, columns);
  return (
    <>
      <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[auto_minmax(0,1fr)] [&_dt]:text-muted-foreground">
        {categorical && (
          <>
            <dt>Category order</dt>
            <dd className="whitespace-pre-wrap">
              {columns.find(({ id }) => id === categorical.factor_id)!.name} ·{' '}
              {categorical.levels.map((label) => `“${label}”`).join(', ')}
            </dd>
          </>
        )}
        <dt>Target</dt>
        <dd className="whitespace-pre-wrap">
          {target} · {plannedChange(request)}
        </dd>
        <dt>Assumptions</dt>
        <dd>
          {responseLabel} · residual SD {request.noise}
        </dd>
        <dt>Design score</dt>
        <dd>
          Rank {fit.rank} / {fit.columns} · {fit.residual_df} residual df ·{' '}
          {proposal.mixed && 'pointwise '}power{' '}
          {fit.power === null ? 'unavailable' : plannerProbability(fit.power)}
        </dd>
      </dl>
      {fit.residual_df === 0 && (
        <div className="font-medium text-warning">
          Saturated design. These runs cannot estimate residual noise.
        </div>
      )}
    </>
  );
}

export function AdoptionEvidence(evidence: ReviewEvidence) {
  const { request, proposal, columns, responseLabel, warnings } = evidence;
  const { interaction_factor_ids: pair, model } = request;
  const sized = 'policy' in evidence;
  const notes = sized ? warnings : [...new Set([...warnings, ...evidence.proposal.warnings])];
  return (
    <div className="space-y-2 wrap-anywhere">
      <div className="flex flex-wrap gap-x-4 gap-y-1 font-medium tabular-nums">
        <span>{countLabel(proposal.runs.length, 'planned unit')}</span>
        {sized ? (
          <span>
            First found among listed layouts ·{' '}
            {countLabel(evidence.proposal.remaining_capacity, 'slot')} left
          </span>
        ) : (
          <>
            <span>{countLabel(evidence.request.centers ?? 0, 'center')}</span>
            <span className="whitespace-pre-wrap">
              Block · {plannerBlock(evidence.request.block_label ?? null)}
            </span>
          </>
        )}
      </div>
      <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[auto_minmax(0,1fr)] [&_dt]:text-muted-foreground">
        <dt>Analysis plan</dt>
        <dd>
          All active factors · {effectsModelLabels[model ?? 'main_effects']}
          {pair?.length
            ? ' · ' + plannerTermLabel(pair, columns)
            : model === 'two_factor_interactions'
              ? ' · All pairs'
              : ''}
        </dd>
        <dt>Numeric coding</dt>
        <dd>
          {columns
            .filter(({ kind }) => kind === 'numeric')
            .map(({ name }) => name)
            .join(', ')}
        </dd>
      </dl>
      {sized ? (
        <>
          <SizingQuestion
            request={evidence.request}
            catalog={evidence}
            columns={columns}
            responseLabel={responseLabel}
          />
          <details open={evidence.ranges.some(({ status }) => status === 'unresolved')}>
            <summary className="cursor-pointer py-1 text-xs font-medium">Run count search</summary>
            <CountRanges ranges={evidence.ranges} found={false} />
          </details>
          <SizedSheet {...evidence} />
        </>
      ) : (
        <ComparisonEvidence {...evidence} />
      )}
      {notes.length > 0 && (
        <ul className="list-disc space-y-1 rounded-md border border-warning/30 bg-warning-bg py-2 pr-3 pl-7 text-warning">
          {notes.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function AdoptionDialog({
  adoption,
  target,
}: {
  adoption: PlannerAdoption;
  target: DesignReview;
}) {
  const id = useId();
  const recovery = useRef<HTMLButtonElement>(null);
  const [reason, setReason] = useState('');
  const { pending, busy, open, changeOpen, error } = adoption;
  const value = pending?.body.reason ?? reason;
  const tooLong = Array.from(value.trim()).length > 1000;
  const { request, proposal, columns } = target;
  const label = decisionLabel(target);
  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      {!open && pending && (
        <Alert variant="warning">
          <AlertDescription layout="row">
            {label} · Adoption unconfirmed
            <Button
              ref={recovery}
              type="button"
              size="sm"
              variant="outline"
              onClick={() => changeOpen(true)}
            >
              Recover adoption
            </Button>
          </AlertDescription>
        </Alert>
      )}
      <DialogContent
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          (recovery.current ?? adoption.outcome.current ?? adoption.trigger.current)?.focus();
        }}
        className="max-h-[90dvh] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:max-w-3xl"
      >
        <DialogHeader reserveCloseSpace>
          <DialogTitle>Review adoption · {label}</DialogTitle>
          <DialogDescription className="sr-only">
            Review the planned settings and analysis plan before saving.
          </DialogDescription>
        </DialogHeader>
        <div className="min-w-0 space-y-3 text-sm">
          <div>
            Saving adds unassigned, independent treatments in the order shown and creates one
            analysis plan revision. Existing units and results stay in place. The revision preserves
            prior Effects fits or records why they were unavailable.
            {!!request.reserve && (
              <>
                {' '}
                The plan sets aside {countLabel(request.reserve, 'slot')} for confirmation without
                creating units or predictions.
              </>
            )}
          </div>
          <AdoptionEvidence {...target} />
          <SheetSettings
            title="Settings to adopt"
            runs={proposal.runs}
            columns={columns}
            axes={request.factors}
          />
        </div>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            adoption.submit(value);
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor={id}>Reason for adoption (required)</Label>
            <textarea
              id={id}
              rows={2}
              required
              readOnly={!!pending}
              className={textareaClass}
              value={value}
              onChange={(event) => setReason(event.target.value)}
              aria-invalid={tooLong}
              aria-describedby={tooLong ? id + '-limit' : undefined}
            />
            {tooLong && (
              <div id={id + '-limit'} role="alert" className="text-sm text-error">
                Use at most 1,000 characters.
              </div>
            )}
          </div>
          {error && (
            <Alert variant="error">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline" disabled={busy}>
                {pending ? 'Close and recover later' : 'Cancel'}
              </Button>
            </DialogClose>
            <Button disabled={busy || !value.trim() || tooLong} type="submit">
              {busy ? 'Saving…' : pending ? 'Retry adoption' : 'Adopt design'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
