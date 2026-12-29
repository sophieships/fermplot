import { z } from 'zod';
import type { AnalysisPlanRevise } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { components } from '@/lib/api/generated/openapi';
import type { ChangeReason } from '@/lib/change-reason';

export const RevisionForm = z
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

export type RevisionTarget = Pick<
  components['schemas']['AnalysisPlanRead'],
  'equivalence_factors' | 'response_options'
> & {
  etag: string;
  document: AnalysisPlanRevise['document'];
  availableVersion: number | null;
  factors: components['schemas']['AnalysisPlanRead']['model_factors'];
  effectsSuggestion: components['schemas']['EffectsModelSuggestion'] | null;
  codingSuggestions: components['schemas']['EffectsFactorCodingSuggestion'][];
};

export type RevisionDraft = RevisionTarget &
  Omit<z.input<typeof RevisionForm>, 'primaryQuestion' | 'effectsModel'> & {
    equivalenceTargets: components['schemas']['AnalysisPlanEquivalenceTarget'][];
    responseLimits: components['schemas']['AnalysisPlanResponseLimit'][];
    primaryQuestion: string;
    effectsModel: string;
    selected: string[];
    pair: string[];
    factorCodings: Record<string, components['schemas']['FactorCoding']>;
    factorStrata: Record<string, components['schemas']['FactorStratum']>;
    changeReason: ChangeReason | null;
    changeReasonNote: string;
  };

const emptyTargets: components['schemas']['AnalysisPlanEquivalenceTarget'][] = [];
const emptyLimits: components['schemas']['AnalysisPlanResponseLimit'][] = [];

export function sameIds(left: string[], right: string[] = []) {
  return left.length === right.length && left.every((id) => right.includes(id));
}

export function initialRevisionDraft(target: RevisionTarget): RevisionDraft {
  return {
    ...target,
    equivalenceTargets: target.document.equivalence_targets ?? emptyTargets,
    responseLimits: target.document.response_limits ?? emptyLimits,
    primaryQuestion: target.document.primary_question ?? '',
    effectsModel: target.document.effects_model ?? '',
    selected: target.document.model_factor_ids ?? [],
    pair: target.document.interaction_factor_ids ?? [],
    factorCodings: Object.fromEntries(
      (target.document.factor_codings ?? []).map(({ factor_id, coding }) => [factor_id, coding])
    ),
    factorStrata: Object.fromEntries(
      (target.document.factor_strata ?? []).map(({ factor_id, stratum }) => [factor_id, stratum])
    ),
    adoptVersion: false,
    reason: '',
    correction: false,
    evidence: '',
    changeReason: null,
    changeReasonNote: '',
  };
}

export function isRevisionUnchanged(draft: RevisionDraft, termsChanged: boolean): boolean {
  const savedCodings = draft.document.factor_codings ?? [];
  const savedStrata = draft.document.factor_strata ?? [];
  return (
    draft.primaryQuestion === (draft.document.primary_question ?? '') &&
    !termsChanged &&
    savedCodings.length === Object.keys(draft.factorCodings).length &&
    savedCodings.every(({ factor_id, coding }) => draft.factorCodings[factor_id] === coding) &&
    savedStrata.length === Object.keys(draft.factorStrata).length &&
    savedStrata.every(({ factor_id, stratum }) => draft.factorStrata[factor_id] === stratum) &&
    draft.equivalenceTargets === (draft.document.equivalence_targets ?? emptyTargets) &&
    draft.responseLimits === (draft.document.response_limits ?? emptyLimits) &&
    !draft.adoptVersion
  );
}

export function buildRevisionPayload(
  draft: RevisionDraft,
  parsed: z.output<typeof RevisionForm>,
  changeReason: ChangeReason
): AnalysisPlanRevise {
  const { primaryQuestion, effectsModel, adoptVersion, reason, correction, evidence } = parsed;
  const note = draft.changeReasonNote.trim();
  const codings = Object.entries(draft.factorCodings).map(([factor_id, coding]) => ({
    factor_id,
    coding,
  }));
  const strata = Object.entries(draft.factorStrata).map(([factor_id, stratum]) => ({
    factor_id,
    stratum,
  }));
  return {
    document: {
      ...draft.document,
      primary_question: primaryQuestion || undefined,
      effects_model: effectsModel || undefined,
      model_factor_ids: draft.selected.length ? draft.selected : undefined,
      interaction_factor_ids: draft.pair.length ? draft.pair : undefined,
      factor_codings: codings.length ? codings : undefined,
      factor_strata: strata.length ? strata : undefined,
      equivalence_targets: draft.equivalenceTargets.length ? draft.equivalenceTargets : undefined,
      response_limits: draft.responseLimits.length ? draft.responseLimits : undefined,
    },
    ...(adoptVersion && { convention_version: draft.availableVersion }),
    ...(reason && { reason }),
    ...(correction && { correction, correction_evidence: evidence }),
    change_reason: changeReason,
    ...(note && { change_reason_note: note }),
  };
}
