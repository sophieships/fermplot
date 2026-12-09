import { type FormEvent, useId, useState } from 'react';
import { z } from 'zod';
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
import type { AnalysisPlanRevise } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { components } from '@/lib/api/generated/openapi';
import { effectsModelLabels } from '@/lib/choice-display';
import { useReviseAnalysisPlan } from '../hooks/use-analysis-plan';
import {
  effectsSuggestionLabel,
  factorCodingLabels,
  factorCodingSuggestionLabel,
  primaryQuestionLabels,
} from '../lib/analysis-plan-display';
import { designSelectClass } from '../lib/design-utils';
import { AnalysisPlanEquivalenceEditor } from './analysis-plan-equivalence-editor';
import { AnalysisPlanLimitsEditor } from './analysis-plan-limits-editor';
import { AnalysisPlanSplitPlot } from './analysis-plan-split-plot';

const RevisionForm = z
  .object({
    primaryQuestion: z.enum(['', 'difference_from_control', 'best_condition']),
    effectsModel: z.enum(['', 'main_effects', 'two_factor_interactions', 'full_quadratic']),
    adoptVersion: z.boolean(),
    reason: z.string().trim(),
    correction: z.boolean(),
    evidence: z.string().trim(),
  })
  .refine(({ correction, evidence }) => !correction || evidence !== '', {
    path: ['evidence'],
    message: 'Enter evidence for the correction.',
  });

type RevisionTarget = Pick<
  components['schemas']['AnalysisPlanRead'],
  'equivalence_factors' | 'response_options'
> & {
  etag: string;
  document: AnalysisPlanRevise['document'];
  availableVersion: number | null;
  effectsSuggestion: components['schemas']['EffectsModelSuggestion'] | null;
  codingSuggestions: components['schemas']['EffectsFactorCodingSuggestion'][];
};
type RevisionDraft = RevisionTarget &
  Omit<z.input<typeof RevisionForm>, 'primaryQuestion' | 'effectsModel'> & {
    equivalenceTargets: components['schemas']['AnalysisPlanEquivalenceTarget'][];
    responseLimits: components['schemas']['AnalysisPlanResponseLimit'][];
    primaryQuestion: string;
    effectsModel: string;
    factorCodings: Record<string, components['schemas']['FactorCoding']>;
    factorStrata: Record<string, components['schemas']['FactorStratum']>;
  };

const emptyTargets: components['schemas']['AnalysisPlanEquivalenceTarget'][] = [];
const emptyLimits: components['schemas']['AnalysisPlanResponseLimit'][] = [];

export function AnalysisPlanRevisionDialog({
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
  const blocked = command.busy || command.conflict || (!target && !command.uncertain);
  const savedCodings = draft?.document.factor_codings ?? [];
  const savedStrata = draft?.document.factor_strata ?? [];
  const unchanged =
    draft &&
    draft.primaryQuestion === (draft.document.primary_question ?? '') &&
    draft.effectsModel === (draft.document.effects_model ?? '') &&
    savedCodings.length === Object.keys(draft.factorCodings).length &&
    savedCodings.every(({ factor_id, coding }) => draft.factorCodings[factor_id] === coding) &&
    savedStrata.length === Object.keys(draft.factorStrata).length &&
    savedStrata.every(({ factor_id, stratum }) => draft.factorStrata[factor_id] === stratum) &&
    draft.equivalenceTargets === (draft.document.equivalence_targets ?? emptyTargets) &&
    draft.responseLimits === (draft.document.response_limits ?? emptyLimits) &&
    !draft.adoptVersion;
  const canSave = !blocked && !unchanged;

  function changeOpen(next: boolean) {
    if (command.busy) return;
    if (next && !command.uncertain && target) {
      setDraft({
        ...target,
        equivalenceTargets: target.document.equivalence_targets ?? emptyTargets,
        responseLimits: target.document.response_limits ?? emptyLimits,
        primaryQuestion: target.document.primary_question ?? '',
        effectsModel: target.document.effects_model ?? '',
        factorCodings: Object.fromEntries(
          (target.document.factor_codings ?? []).map(({ factor_id, coding }) => [factor_id, coding])
        ),
        factorStrata: Object.fromEntries(
          (target.document.factor_strata ?? []).map(({ factor_id, stratum }) => [
            factor_id,
            stratum,
          ])
        ),
        adoptVersion: false,
        reason: '',
        correction: false,
        evidence: '',
      });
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
    if (!parsed.success) return;
    const { primaryQuestion, effectsModel, adoptVersion, reason, correction, evidence } =
      parsed.data;
    const factorCodings = Object.entries(draft.factorCodings).map(([factor_id, coding]) => ({
      factor_id,
      coding,
    }));
    const factorStrata = Object.entries(draft.factorStrata).map(([factor_id, stratum]) => ({
      factor_id,
      stratum,
    }));
    const receipt = await command.revise(
      {
        document: {
          ...draft.document,
          primary_question: primaryQuestion || undefined,
          effects_model: effectsModel || undefined,
          factor_codings: factorCodings.length ? factorCodings : undefined,
          factor_strata: factorStrata.length ? factorStrata : undefined,
          equivalence_targets: draft.equivalenceTargets.length
            ? draft.equivalenceTargets
            : undefined,
          response_limits: draft.responseLimits.length ? draft.responseLimits : undefined,
        },
        ...(adoptVersion && { convention_version: draft.availableVersion }),
        ...(reason && { reason }),
        ...(correction && { correction, correction_evidence: evidence }),
      },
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
                  onChange={(event) => setDraft({ ...draft, effectsModel: event.target.value })}
                >
                  <option value="">{effectsSuggestionLabel(draft.effectsSuggestion)}</option>
                  {Object.entries(effectsModelLabels).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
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
                <Label htmlFor={`${id}-reason`}>Reason</Label>
                <Input
                  id={`${id}-reason`}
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
