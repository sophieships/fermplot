import {
  queryOptions,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { readDurableCommand, sessionCommandHold } from '@/hooks/use-durable-command';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import type { StagedSourceFileReceipt } from '@/lib/api/endpoints/source-files';
import { sourceFilesAPI, type TableChoice } from '@/lib/api/endpoints/source-files';
import { removeSession, signedInStorageKey, writeSessionJson } from '@/lib/storage';
import { SourceFileSplitBodySchema } from '@/lib/validation/source-file-splits.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { draftLayout, type LayoutAnswers } from '../lib/layout-answers';
import { SPLIT_OPERATION } from '../lib/layout-split';
import { type MatchRoute, opening } from '../lib/profile-matches';
import type { ReviewFile } from '../lib/upload-destination';
import { reviewSlot, type SavedLayout, trackReview, useReplaceReview } from './source-review';
import { plainUploadRefusal } from './use-plain-upload';
import { useRulePreview } from './use-rule-preview';

const PROPOSED: TableChoice = { sheet: null, headerRow: null };
const NO_ANSWERS: LayoutAnswers = {};
type SplitReview = { profile: LayoutFields; recovering: boolean };

export function inspectionOptions(scopeKey: string, stagedId: string | null, target: TableChoice) {
  return queryOptions({
    queryKey: ['source-file-inspection', scopeKey, stagedId, target.sheet, target.headerRow],
    queryFn:
      stagedId === null
        ? skipToken
        : ({ signal, client, queryKey }) =>
            sourceFilesAPI.inspect(
              stagedId,
              target,
              { signal },
              trackReview(client, scopeKey, stagedId, queryKey)
            ),
    retry: false,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/**
 * Stages a file and opens it on the profiles it matches, or drafts a new profile's layout
 * from the chosen table and answers and previews each draft.
 */
export function useLayoutReview(
  file: ReviewFile | SavedLayout,
  timezone: string,
  existingId?: string
) {
  const restored = 'stagedId' in file ? file : null;
  const savedId = 'staged' in file ? file.staged.id : restored?.stagedId;
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const signature = commandSignature(
    'source_files.stage',
    file instanceof File ? [file.name, file.size, file.lastModified] : [savedId]
  );
  const slot = signedInStorageKey(scopeKey, signature);
  const hold = useMemo(() => sessionCommandHold(slot), [slot]);
  const [splitting, setSplitting] = useState<SplitReview | null>(null);
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
    hold,
    onReceipt: (receipt) => {
      const pendingSplit = readDurableCommand(
        scopeKey,
        SPLIT_OPERATION,
        receipt.result.id,
        SourceFileSplitBodySchema
      );
      if (pendingSplit) {
        hold.write({ signature, key: receipt.idempotency_key });
        setSplitting({ profile: pendingSplit.layout_profile, recovering: true });
      }
    },
  });
  const stagedId = existingId ?? savedId ?? stage.receipt?.result.id ?? null;
  const replaceReview = useReplaceReview(scopeKey, stagedId);
  const [choice, setChoice] = useState<TableChoice>(restored?.choice ?? PROPOSED);
  const [answered, setAnswered] = useState<Readonly<Record<string, LayoutAnswers>>>(
    restored?.answered ?? {}
  );
  const [route, setRoute] = useState<MatchRoute>(restored?.route ?? 'matches');

  const [editedName, setName] = useState(restored?.profileName);
  const inspectionOf = (target: TableChoice) => inspectionOptions(scopeKey, stagedId, target);
  const inspection = useQuery({ ...inspectionOf(choice), enabled: splitting === null });
  // The table shown changes only once its inspection is in: a refused choice keeps the last one.
  const reinspect = useMutation({
    mutationFn: (target: TableChoice) =>
      client.fetchQuery({ ...inspectionOf(target), retry: false }),
  });

  const choiceKey = JSON.stringify([choice.sheet, choice.headerRow]);
  const answers = answered[choiceKey] ?? NO_ANSWERS;
  const name =
    editedName ?? inspection.data?.suggested_profile_name ?? file.name.replace(/\.[^.]+$/, '');
  const proposal = inspection.data?.proposal ?? null;
  const container = inspection.data?.container ?? null;
  const unknownContainer =
    container !== null && container.kind !== 'workbook' && container.kind !== 'delimited';
  const draft = !unknownContainer && proposal ? draftLayout(proposal, answers) : null;
  const [clock, setClock] = useState<{ key: string; choice: LayoutFields } | null>(null);
  const clockKey = JSON.stringify([stagedId, choiceKey, timezone, answers]);
  const decision = clock?.key === clockKey ? clock : null;
  const profile =
    draft?.profile && decision
      ? { ...draft.profile, clock_review: decision.choice }
      : (draft?.profile ?? null);
  const zone = timezone || null;

  const opened =
    !unknownContainer && !draft?.unknownQuestion && inspection.data
      ? opening(route, inspection.data.matches)
      : null;
  const library =
    route === 'matches' && !inspection.data?.matches.some((m) => m.kind === 'exact')
      ? inspection.data?.library
      : undefined;
  const rules = useRulePreview(
    splitting || reinspect.isPending ? null : stagedId,
    opened === null && !library?.length ? profile : null,
    zone,
    { initialEdits: restored?.edited }
  );

  const target = reinspect.isPending ? reinspect.variables : choice;
  const key = existingId ? null : reviewSlot(scopeKey);
  const { edited } = rules;
  useEffect(() => {
    if (!key) return;
    if (splitting) removeSession(key);
    else if (stagedId)
      writeSessionJson(key, {
        stagedId,
        name: file.name,
        timezone,
        choice: target,
        answered,
        edited,
        route,
        profileName: name,
      });
  }, [key, stagedId, file.name, timezone, target, answered, route, edited, splitting, name]);

  const answer = (key: string, optionId: string) => {
    if (answers[key] !== optionId) replaceReview();
    setAnswered((current) => ({
      ...current,
      [choiceKey]: { ...current[choiceKey], [key]: optionId },
    }));
  };
  const choose = (target: TableChoice) => {
    replaceReview();
    if (reinspect.isPending) void client.cancelQueries(inspectionOf(reinspect.variables));
    if (opened && 'extend' in opened) setRoute(opened.extend);
    reinspect.mutate(target, { onSuccess: () => setChoice(target) });
  };
  const tableQuestion = proposal?.questions.find((question) => question.kind === 'table') ?? null;
  const drafted = tableQuestion?.options.find((option) => Object.keys(option.sets).length > 0);
  const chooseTable = (sheet: string | null, headerRow: number) => {
    const at = drafted?.table;
    if (tableQuestion && drafted && at?.sheet === sheet && at.header_row === headerRow) {
      reinspect.reset();
      answer(tableQuestion.id, drafted.id);
    } else {
      choose({ sheet, headerRow });
    }
  };

  return {
    name,
    setName,
    stage: () =>
      file instanceof File
        ? stage.run(signature, (key) => sourceFilesAPI.stage(file, key))
        : undefined,
    staging: stage.busy,
    stageError: stage.error,
    stagedId,
    inspection,
    unknownContainer,
    choice,
    choosing: reinspect.isPending ? reinspect.variables : null,
    choiceError: reinspect.error,
    retryChoice: () => reinspect.variables && choose(reinspect.variables),
    choose,
    chooseTable,
    tableQuestion,
    tableConfirmed: tableQuestion === null || answers[tableQuestion.id] !== undefined,
    proposal,
    draft,
    answers,
    answer,
    rules,
    preview: rules.preview,
    decision,
    reviewClock: (choice: LayoutFields) => setClock({ key: clockKey, choice }),
    resetClock: () => setClock(null),
    splitting,
    split: (profile: LayoutFields | null) =>
      setSplitting(profile === null ? null : { profile, recovering: false }),
    retainStage: () => {
      if (stage.receipt) hold.write({ signature, key: stage.receipt.idempotency_key });
    },
    releaseStage: () => {
      if (stage.receipt && hold.read()?.key === stage.receipt.idempotency_key) hold.clear();
    },
    opened,
    library,
    route: setRoute,
  };
}
