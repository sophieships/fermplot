import { type FormEvent, useId, useState } from 'react';
import { z } from 'zod';
import { ChangeReasonField } from '@/components/change-reason-field';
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
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { validateChangeReason } from '@/lib/change-reason';
import { effectsModelLabels } from '@/lib/choice-display';
import { useReviseAnalysisPlan } from '../hooks/use-analysis-plan';
import {
  effectsSuggestionLabel,
  factorCodingLabels,
  factorCodingSuggestionLabel,
  primaryQuestionLabels,
} from '../lib/analysis-plan-display';
import {
  buildRevisionPayload,
  initialRevisionDraft,
  isRevisionUnchanged,
  type RevisionDraft,
  RevisionForm,
  type RevisionTarget,
  sameIds,
} from '../lib/analysis-plan-draft';
import { designSelectClass } from '../lib/design-utils';
import { AnalysisPlanEquivalenceEditor } from './analysis-plan-equivalence-editor';
import { AnalysisPlanLimitsEditor } from './analysis-plan-limits-editor';
import { AnalysisPlanSplitPlot } from './analysis-plan-split-plot';

export default function AnalysisPlanRevisionDialog({
  experimentId,
  target,
}: {
  experimentId: string;
  target?: RevisionTarget;
}) {
  const id = useId();
  const command = useReviseAnalysisPlan(experimentId);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<RevisionDraft | null>(null);
  const [attempted, setAttempted] = useState(false);
  const parsed = draft && RevisionForm.safeParse(draft);
  const evidenceError =
    attempted && parsed && !parsed.success
      ? z.flattenError(parsed.error).fieldErrors.evidence?.[0]
      : undefined;
  const changeReasonError =
    attempted && draft
      ? validateChangeReason(
          { change_reason: draft.changeReason, change_reason_note: draft.changeReasonNote },
          { required: true }
        )
      : null;
  const blocked = command.busy || command.conflict || (!target && !command.uncertain);
  const termsChanged = Boolean(
    draft &&
      (!sameIds(draft.selected, draft.document.model_factor_ids) ||
        !sameIds(draft.pair, draft.document.interaction_factor_ids) ||
        draft.effectsModel !== (draft.document.effects_model ?? ''))
  );
  const needsReason = Boolean(
    draft && termsChanged && (draft.selected.length || draft.pair.length)
  );
  const unchanged = draft ? isRevisionUnchanged(draft, termsChanged) : false;
  const modeled =
    draft?.factors.filter(({ id }) => !draft.selected.length || draft.selected.includes(id)) ?? [];
  const unavailable =
    draft &&
    [...draft.selected, ...draft.pair].some((id) => !modeled.some((item) => item.id === id));
  const canSave =
    !blocked && !unchanged && !unavailable && (!needsReason || Boolean(draft?.reason.trim()));

  function changeOpen(next: boolean) {
    if (command.busy) return;
    if (next && !command.uncertain && target) {
      setDraft(initialRevisionDraft(target));
      setAttempted(false);
      command.reset();
    }
    setOpen(next);
  }

  function changeCoding(factorId: string, value: string) {
    const selected = z.enum(['', 'number', 'categories']).safeParse(value);
    if (!draft || !selected.success) return;
    const factorCodings = { ...draft.factorCodings };
    if (selected.data) factorCodings[factorId] = selected.data;
    else delete factorCodings[factorId];
    setDraft({ ...draft, factorCodings });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || !parsed || !canSave) return;
    setAttempted(true);
    const reasonIssue = validateChangeReason(
      { change_reason: draft.changeReason, change_reason_note: draft.changeReasonNote },
      { required: true }
    );
    if (!parsed.success || reasonIssue || draft.changeReason === null) return;
    const receipt = await command.revise(
      buildRevisionPayload(draft, parsed.data, draft.changeReason),
      draft.etag
    );
    if (receipt) setOpen(false);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      {(target || command.busy || command.uncertain) && (
        <DialogTrigger asChild>
          <Button type="button" variant="outline" size="sm">
            Revise
          </Button>
        </DialogTrigger>
      )}
      {draft && (
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Revise analysis plan</DialogTitle>
            <DialogDescription className="sr-only">
              Edit the current analysis plan.
            </DialogDescription>
          </DialogHeader>
          <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
            <fieldset className="min-w-0 space-y-4" disabled={blocked || command.uncertain}>
              <div className="space-y-1">
                <Label htmlFor={`${id}-question`}>Primary question</Label>
                <select
                  id={`${id}-question`}
                  className={designSelectClass}
                  value={draft.primaryQuestion}
                  onChange={(event) => setDraft({ ...draft, primaryQuestion: event.target.value })}
                >
                  {Object.entries(primaryQuestionLabels).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1">
                <Label htmlFor={`${id}-effects-model`}>Effects model</Label>
                <select
                  id={`${id}-effects-model`}
                  className={designSelectClass}
                  value={draft.effectsModel}
                  onChange={(event) =>
                    setDraft({ ...draft, effectsModel: event.target.value, pair: [] })
                  }
                >
                  <option value="">
                    {effectsSuggestionLabel(
                      sameIds(draft.selected, draft.document.model_factor_ids)
                        ? draft.effectsSuggestion
                        : null
                    )}
                  </option>
                  {Object.entries(effectsModelLabels).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
              {(draft.factors.length > 1 || unavailable) && (
                <fieldset className="min-w-0 space-y-2">
                  <legend className="text-sm font-medium">Model factors</legend>
                  {unavailable && (
                    <p role="alert" className="text-sm text-error">
                      A selected factor is unavailable. Reset the selection to continue.
                    </p>
                  )}
                  <div className="flex flex-wrap gap-x-4 gap-y-1">
                    {draft.factors.map(({ id, name }) => {
                      const checked = !draft.selected.length || draft.selected.includes(id);
                      return (
                        <label
                          key={id}
                          className="flex min-h-6 items-center gap-2 text-sm wrap-anywhere"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={checked && modeled.length === 1}
                            onChange={() => {
                              const ids = modeled.map((item) => item.id);
                              const selected = checked
                                ? ids.filter((key) => key !== id)
                                : [...ids, id];
                              setDraft({
                                ...draft,
                                selected: selected.length === draft.factors.length ? [] : selected,
                                pair: draft.pair.includes(id) ? [] : draft.pair,
                              });
                            }}
                          />
                          {name}
                        </label>
                      );
                    })}
                  </div>
                  {draft.effectsModel === 'two_factor_interactions' && modeled.length >= 2 && (
                    <div className="space-y-1">
                      <Label htmlFor={`${id}-interaction`}>Interaction</Label>
                      <select
                        id={`${id}-interaction`}
                        className={designSelectClass}
                        value={draft.pair.join(',')}
                        onChange={(event) =>
                          setDraft({
                            ...draft,
                            pair: event.target.value ? event.target.value.split(',') : [],
                          })
                        }
                      >
                        <option value="">All pairs</option>
                        {modeled.flatMap((a, i) =>
                          modeled.slice(i + 1).map((b) => {
                            const key = [a.id, b.id].sort().join(',');
                            return (
                              <option key={key} value={key}>
                                {a.name} × {b.name}
                              </option>
                            );
                          })
                        )}
                      </select>
                    </div>
                  )}
                  {(draft.selected.length > 0 || draft.pair.length > 0) && (
                    <Button
                      variant="outline"
                      size="sm"
                      type="button"
                      onClick={() => setDraft({ ...draft, selected: [], pair: [] })}
                    >
                      Reset model selection
                    </Button>
                  )}
                </fieldset>
              )}
              {draft.codingSuggestions.map(({ factor_id, name, coding }) => (
                <div key={factor_id} className="space-y-1">
                  <Label htmlFor={`${id}-${factor_id}`}>{name}</Label>
                  <select
                    id={`${id}-${factor_id}`}
                    className={designSelectClass}
                    value={draft.factorCodings[factor_id] ?? ''}
                    onChange={(event) => changeCoding(factor_id, event.target.value)}
                  >
                    <option value="">{factorCodingSuggestionLabel(coding)}</option>
                    {Object.entries(factorCodingLabels).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
              <AnalysisPlanSplitPlot
                experimentId={experimentId}
                factors={draft.factors}
                strata={draft.factorStrata}
                onChange={(factorId, stratum) => {
                  const factorStrata = { ...draft.factorStrata };
                  if (stratum) factorStrata[factorId] = stratum;
                  else delete factorStrata[factorId];
                  setDraft({ ...draft, factorStrata });
                }}
              />
              <AnalysisPlanEquivalenceEditor
                options={draft}
                targets={draft.equivalenceTargets}
                onChange={(equivalenceTargets) => setDraft({ ...draft, equivalenceTargets })}
              />
              <AnalysisPlanLimitsEditor
                responses={draft.response_options}
                limits={draft.responseLimits}
                onChange={(responseLimits) => setDraft({ ...draft, responseLimits })}
              />
              {draft.availableVersion !== null && (
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={draft.adoptVersion}
                    onChange={(event) => setDraft({ ...draft, adoptVersion: event.target.checked })}
                  />
                  Adopt version {draft.availableVersion}
                </label>
              )}
              <div className="space-y-1">
                <Label htmlFor={`${id}-reason`}>Reason{needsReason && ' (required)'}</Label>
                <Input
                  id={`${id}-reason`}
                  required={needsReason}
                  value={draft.reason}
                  onChange={(event) => setDraft({ ...draft, reason: event.target.value })}
                />
              </div>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={draft.correction}
                  onChange={(event) => setDraft({ ...draft, correction: event.target.checked })}
                />
                Correction
              </label>
              {draft.correction && (
                <div className="space-y-1">
                  <Label htmlFor={`${id}-evidence`}>Correction evidence</Label>
                  <Input
                    id={`${id}-evidence`}
                    required
                    value={draft.evidence}
                    aria-invalid={Boolean(evidenceError)}
                    aria-describedby={evidenceError ? `${id}-evidence-error` : undefined}
                    onChange={(event) => setDraft({ ...draft, evidence: event.target.value })}
                  />
                  {evidenceError && (
                    <p id={`${id}-evidence-error`} className="text-error text-sm" role="alert">
                      {evidenceError}
                    </p>
                  )}
                </div>
              )}
              <ChangeReasonField
                required
                reason={draft.changeReason}
                note={draft.changeReasonNote}
                error={changeReasonError}
                disabled={blocked || command.uncertain}
                idPrefix={`${id}-change-reason`}
                onReasonChange={(next) => setDraft({ ...draft, changeReason: next })}
                onNoteChange={(next) => setDraft({ ...draft, changeReasonNote: next })}
              />
            </fieldset>
            {command.error && (
              <Alert variant="error">
                <AlertDescription>{command.error}</AlertDescription>
              </Alert>
            )}
            <DialogFooter>
              <DialogClose asChild>
                <Button type="button" variant="outline" disabled={command.busy}>
                  {command.conflict || command.uncertain ? 'Close dialog' : 'Cancel'}
                </Button>
              </DialogClose>
              <Button type="submit" disabled={!canSave}>
                {command.busy ? 'Saving…' : command.uncertain ? 'Retry revision' : 'Save changes'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      )}
    </Dialog>
  );
}
