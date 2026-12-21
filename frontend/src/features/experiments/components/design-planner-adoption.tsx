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
import type { DesignReview, PlannerAdoption } from '../hooks/use-planner-adoption';
import { termLabel } from '../lib/effects-display';
import { plannedChange } from '../lib/planner-draft';
import { mixedComparison } from '../lib/planner-mixed';
import {
  plannerBlock,
  plannerProbability,
  proposalLabel,
  SheetSettings,
} from './design-planner-table';

function score({ mixed, metrics }: DesignReview['proposal']) {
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
  const fit = score(review.proposal);
  if (!fit || fit.rank !== fit.columns) {
    return (
      <span className="text-xs text-muted-foreground">
        Adoption requires a scored design with full rank.
      </span>
    );
  }
  return (
    <Button
      ref={adoption.trigger}
      type="button"
      size="sm"
      disabled={adoption.busy || !!adoption.pending}
      onClick={() => adoption.begin(review)}
    >
      Review adoption
    </Button>
  );
}

type Evidence = Omit<DesignReview, 'digest' | 'etag'>;
export function AdoptionEvidence({
  request,
  proposal,
  warnings,
  columns,
  responseLabel,
}: Evidence) {
  const fit = score(proposal)!;
  const { interaction_factor_ids: pair, model, categorical } = request;
  const term = (ids: string[]) =>
    termLabel(ids.map((id) => columns.find((item) => item.id === id)!.name));
  const target = proposal.mixed
    ? mixedComparison(proposal.mixed.comparisons[0], columns)
    : term(request.term);
  const notes = [...new Set([...warnings, ...proposal.warnings])];
  return (
    <div className="space-y-2 wrap-anywhere">
      <div className="flex flex-wrap gap-x-4 gap-y-1 font-medium tabular-nums">
        <span>
          {countLabel(proposal.runs.length, 'planned unit')} ·{' '}
          {countLabel(request.centers ?? 0, 'center')}
        </span>
        <span className="whitespace-pre-wrap">
          Block · {plannerBlock(request.block_label ?? null)}
        </span>
      </div>
      <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[auto_minmax(0,1fr)] [&_dt]:text-muted-foreground">
        <dt>Analysis plan</dt>
        <dd>
          All active factors · {effectsModelLabels[model ?? 'main_effects']}
          {pair?.length
            ? ' · ' + term(pair)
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
  const label = proposalLabel(proposal.key);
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
                The comparison sets aside {countLabel(request.reserve, 'slot')} for confirmation
                without creating units or predictions.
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
