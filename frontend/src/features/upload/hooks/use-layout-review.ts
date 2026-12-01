'use client';

import {
  queryOptions,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import type { StagedSourceFileReceipt } from '@/lib/api/endpoints/source-files';
import { sourceFilesAPI, type TableChoice } from '@/lib/api/endpoints/source-files';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { draftLayout, type LayoutAnswers } from '../lib/layout-answers';
import { type MatchRoute, opening } from '../lib/profile-matches';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';
import { useRulePreview } from './use-rule-preview';

const PROPOSED: TableChoice = { sheet: null, headerRow: null };
const NO_ANSWERS: LayoutAnswers = {};

/**
 * Stages a file and opens it on the profiles it matches, or drafts a new profile's layout
 * from the chosen table and answers and previews each draft.
 */
export function useLayoutReview(file: File, timezone: string) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });
  const stagedId = stage.receipt?.result.id ?? null;
  const [choice, setChoice] = useState<TableChoice>(PROPOSED);
  const [answered, setAnswered] = useState<Readonly<Record<string, LayoutAnswers>>>({});
  const [splitting, setSplitting] = useState<LayoutFields | null>(null);
  const [route, setRoute] = useState<MatchRoute>('matches');

  const inspectionOf = (target: TableChoice) =>
    queryOptions({
      queryKey: ['source-file-inspection', scopeKey, stagedId, target.sheet, target.headerRow],
      queryFn:
        stagedId === null
          ? skipToken
          : ({ signal }) => sourceFilesAPI.inspect(stagedId, target, { signal }),
      staleTime: Number.POSITIVE_INFINITY,
    });
  const inspection = useQuery(inspectionOf(choice));
  // The table shown changes only once its inspection is in: a refused choice keeps the last one.
  const reinspect = useMutation({
    mutationFn: (target: TableChoice) =>
      client.fetchQuery({ ...inspectionOf(target), retry: false }),
  });

  const choiceKey = JSON.stringify([choice.sheet, choice.headerRow]);
  const answers = answered[choiceKey] ?? NO_ANSWERS;
  const proposal = inspection.data?.proposal ?? null;
  const container = inspection.data?.container ?? null;
  const unknownContainer =
    container !== null && container.kind !== 'workbook' && container.kind !== 'delimited';
  const draft = !unknownContainer && proposal ? draftLayout(proposal, answers) : null;
  const profile = draft?.profile ?? null;
  const zone = timezone || null;

  const opened =
    !unknownContainer && !draft?.unknownQuestion && inspection.data
      ? opening(route, inspection.data.matches)
      : null;
  const rules = useRulePreview(stagedId, opened === null ? profile : null, zone);

  const answer = (key: string, optionId: string) =>
    setAnswered((current) => ({
      ...current,
      [choiceKey]: { ...current[choiceKey], [key]: optionId },
    }));
  const choose = (target: TableChoice) =>
    reinspect.mutate(target, { onSuccess: () => setChoice(target) });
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
    stage: () =>
      stage.run(commandSignature('source_files.stage', [fileIdentity(file)]), (key) =>
        sourceFilesAPI.stage(file, key)
      ),
    staging: stage.busy,
    stageError: stage.error,
    stagedId,
    inspection,
    unknownContainer,
    choice,
    choosing: reinspect.isPending ? reinspect.variables : null,
    choiceError: reinspect.error,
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
    splitting,
    split: setSplitting,
    opened,
    route: setRoute,
  };
}
