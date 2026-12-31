import { queryOptions, skipToken, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDurableCommand } from '@/hooks/use-durable-command';
import type { CommandRefusal } from '@/hooks/use-receipt-command';
import {
  type IngestedSource,
  type LayoutQuestion,
  type SourceFileSplitReceipt,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { importText } from '@/lib/import-message';
import { boundedStatusRetry } from '@/lib/ingestion-polling';

import {
  type SourceFileSplitBody,
  SourceFileSplitBodySchema,
  SplitDuplicateRefusalSchema,
  SplitRowsRefusalSchema,
} from '@/lib/validation/source-file-splits.schema';
import { type LayoutFields, LayoutFieldsSchema } from '@/lib/validation/source-files.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { applies, asRecord, type LayoutAnswers } from '../lib/layout-answers';
import {
  placeProblems,
  SPLIT_DUPLICATE_MESSAGE,
  SPLIT_OPERATION,
  type SplitPlace,
  type SplitRow,
  splitRequest,
} from '../lib/layout-split';
import { trackReview } from './source-review';
import { plainUploadRefusal } from './use-plain-upload';

const POLL_MS = 2000;
const NOWHERE: SplitPlace = { kind: 'none' };

type Refused = Readonly<Record<string, string>>;

export type SplitRecovery = {
  recovering: boolean;
  questions?: LayoutQuestion[];
  retainStage?: () => void;
  releaseStage?: () => void;
  onSplit?: (id: string) => void;
  dropRuns?: ReadonlyMap<string, { id: string; name: string }>;
};

function splitRefusal(failure: unknown, onRows: (refused: Refused) => void): CommandRefusal | null {
  const detail = isAPIError(failure) ? problemDetail(failure.body, SplitRowsRefusalSchema) : null;
  if (detail) {
    onRows(Object.fromEntries(detail.errors.map((row) => [row.series, importText(row.code)])));
    return { error: 'The marked rows were refused. No run was created.' };
  }
  if (isAPIError(failure) && failure.status === 412) {
    return { error: 'A study changed since its units were chosen. Choose them again.' };
  }
  return plainUploadRefusal(failure);
}

export function seriesOptions(
  scopeKey: string,
  stagedId: string | null,
  profile: LayoutFields | null
) {
  return queryOptions({
    queryKey: ['source-file-series', scopeKey, stagedId, profile],
    queryFn:
      stagedId && profile
        ? ({ signal, client, queryKey }) =>
            sourceFilesAPI.series(
              stagedId,
              { layout_profile: profile },
              { signal },
              trackReview(client, scopeKey, stagedId, queryKey)
            )
        : skipToken,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });
}

/** Lists a staged file's series under a profile, pairs each with a place, splits and follows it. */
export function useLayoutSplit(
  stagedId: string,
  profile: LayoutFields,
  timezone: string | null,
  recovery?: SplitRecovery
) {
  const { scopeKey } = useCurrentUser();
  const [places, setPlaces] = useState<Readonly<Record<string, SplitPlace>>>({});
  const [refused, setRefused] = useState<Refused>({});
  const [duplicateRefusal, setDuplicateRefusal] = useState<IngestedSource | null>(null);
  const [answers, setAnswers] = useState<LayoutAnswers>({});
  const [clock, setClock] = useState<LayoutFields | null>(null);
  const [prompt, setPrompt] = useState<LayoutFields | null>(null);
  const command = useDurableCommand<SourceFileSplitBody, SourceFileSplitReceipt>({
    operation: SPLIT_OPERATION,
    target: stagedId,
    input: SourceFileSplitBodySchema,
    send: (body, key) => {
      recovery?.retainStage?.();
      return sourceFilesAPI.split(stagedId, body, key);
    },
    refusal: (failure) => {
      const detail = isAPIError(failure) ? problemDetail(failure.body, LayoutFieldsSchema) : null;
      if (detail?.code === 'clock_review_required') {
        setPrompt(detail);
        return { error: 'Check the instrument date before splitting.' };
      }
      const duplicate = isAPIError(failure)
        ? problemDetail(failure.body, SplitDuplicateRefusalSchema)
        : null;
      if (duplicate) {
        setDuplicateRefusal(duplicate.ingested_source);
        return { error: `${SPLIT_DUPLICATE_MESSAGE}.` };
      }
      return splitRefusal(failure, setRefused);
    },
    resumes: (body) =>
      recovery?.recovering === true ||
      (body.timezone === timezone &&
        JSON.stringify(body.layout_profile) === JSON.stringify(profile)),
    onSettled: recovery?.releaseStage,
    onReceipt: (receipt) => recovery?.onSplit?.(receipt.result.id),
  });
  const splitId = command.receipt?.result.id ?? null;
  const readStaged = splitId === null && (!recovery?.recovering || command.error !== null);
  const detail = useQuery({
    queryKey: ['staged-source-file', scopeKey, stagedId],
    queryFn: readStaged ? ({ signal }) => sourceFilesAPI.get(stagedId, { signal }) : skipToken,
    retry: false,
  });
  const listing = useQuery(seriesOptions(scopeKey, readStaged ? stagedId : null, profile));
  const outcome = useQuery({
    queryKey: ['source-file-split', scopeKey, splitId],
    queryFn:
      splitId === null ? skipToken : ({ signal }) => sourceFilesAPI.readSplit(splitId, { signal }),
    ...boundedStatusRetry((error) => !isAccessRefusal(error)),
    refetchInterval: ({ state }) =>
      state.status === 'error' || state.data?.active === 0 ? false : POLL_MS,
  });

  const used = detail.data?.imported_series?.labels ?? [];
  const rows: SplitRow[] = (listing.data?.series ?? [])
    .filter(({ label }) => !used.includes(label))
    .map(({ label, row_count }) => ({
      label,
      rowCount: row_count,
      place:
        places[label] ??
        (recovery?.dropRuns?.has(label)
          ? { kind: 'run', run: recovery.dropRuns.get(label) ?? null }
          : NOWHERE),
    }));

  const place = (label: string, next: SplitPlace) => {
    setPlaces((current) => ({ ...current, [label]: next }));
    setRefused((current) =>
      Object.fromEntries(Object.entries(current).filter(([series]) => series !== label))
    );
  };
  const placeEmpty = (name: (label: string) => string) =>
    setPlaces((current) => {
      const filled = { ...current };
      for (const { label, place } of rows) {
        if (place.kind === 'none') {
          filled[label] = { kind: 'new', name: name(label) };
        }
      }
      return filled;
    });
  const choices = { ...asRecord(profile.row_choices) };
  const questions = (recovery?.questions ?? []).filter(
    (q) =>
      rows.some(
        (row) =>
          row.place.kind !== 'none' && applies(q, { ...profile, series: { select: row.label } })
      ) &&
      !q.options.some((option) =>
        Object.entries(option.sets).some(
          ([path, value]) => choices[path.slice('row_choices.'.length)] === value
        )
      )
  );
  const submit = () => {
    for (const q of questions) {
      const option = q.options.find((o) => o.id === answers[q.id]);
      if (!option) return;
      for (const [path, value] of Object.entries(option.sets))
        choices[path.slice('row_choices.'.length)] = value;
    }
    const body = splitRequest(
      rows,
      {
        ...profile,
        ...(questions.length ? { row_choices: choices } : {}),
        ...(clock ? { clock_review: clock } : {}),
      },
      timezone
    );
    setRefused({});
    return command.run(body);
  };

  return {
    questions,
    answers,
    answer: (key: string, option: string) => setAnswers((prev) => ({ ...prev, [key]: option })),
    prompt,
    reviewClock: (choice: LayoutFields) => {
      setClock(choice);
      setPrompt(null);
    },
    detail,
    listing,
    rows,
    problems: placeProblems(rows),
    refused,
    duplicateRefusal,
    place,
    placeEmpty,
    submit,
    submitting: command.busy,
    error: command.error,
    splitId,
    outcome,
  };
}

export type LayoutSplit = ReturnType<typeof useLayoutSplit>;
