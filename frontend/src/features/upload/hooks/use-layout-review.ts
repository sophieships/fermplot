'use client';

import {
  keepPreviousData,
  queryOptions,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type TableChoice, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import type {
  LayoutFields,
  StagedSourceFileReceipt,
} from '@/lib/validation/source-files.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type LayoutAnswers, draftLayout } from '../lib/layout-answers';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

const PROPOSED: TableChoice = { sheet: null, headerRow: null };
const NO_ANSWERS: LayoutAnswers = {};

/** Stages a file, drafts its layout from the chosen table and answers, and previews each draft. */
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
  const draft = proposal ? draftLayout(proposal, answers) : null;
  const profile = draft?.profile ?? null;
  const zone = timezone || null;

  const preview = useQuery({
    queryKey: ['source-file-preview', scopeKey, stagedId, profile, zone],
    queryFn:
      stagedId === null || profile === null
        ? skipToken
        : async ({ signal }) => ({
            profile,
            preview: await sourceFilesAPI.preview(
              stagedId,
              { layout_profile: profile, timezone: zone },
              { signal }
            ),
          }),
    placeholderData: keepPreviousData,
    retry: false,
  });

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
    preview,
    splitting,
    split: setSplitting,
  };
}
