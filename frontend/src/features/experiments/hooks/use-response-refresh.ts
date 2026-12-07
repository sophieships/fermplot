'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { OpenPreparedRefreshStatusSchema } from '@/lib/validation/prepared-study.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useResponseJobCommand } from './use-response-jobs';
import { runnableResponses } from './use-study-results';

export function useResponseRefresh(
  experiment: Experiment,
  study: PreparedStudy | undefined,
  pageSelectionKey: string,
  enabled: boolean,
  onDenied: () => void
) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const command = useResponseJobCommand({ experimentId: experiment.id, onDenied });
  const commandRef = useRef(command);
  commandRef.current = command;
  const issued = useRef(new Set<string>());
  // A successful refresh may reorder the matrix; that must not start another cohort page.
  const openedPage = useRef<{ key: string; runIds: Set<string> } | null>(null);
  const prior = useRef(new Map<string, string | null>());
  const [updated, setUpdated] = useState<ReadonlySet<string>>(new Set());
  const selection = useMemo(() => {
    const currentRows =
      study?.rows.filter((row) => !row.archived && !row.reference_removed_at) ?? [];
    const rows = currentRows.filter(
      (row) => openedPage.current?.key !== pageSelectionKey || openedPage.current.runIds.has(row.id)
    );
    const currentCells = currentRows.flatMap((row) => row.cells);
    const cells = rows.flatMap((row) => row.cells.map((cell) => ({ runId: row.id, cell })));
    const specVersionIds = runnableResponses(study)
      .map((response) => response.spec_version_id)
      .sort();
    return {
      currentBody: {
        run_ids: currentRows.map((row) => row.id).sort(),
        spec_version_ids: specVersionIds,
      },
      body: {
        run_ids: rows.map((row) => row.id).sort(),
        spec_version_ids: specVersionIds,
      },
      identities: cells
        .filter(({ cell }) => cell.refresh)
        .map(({ runId, cell }) => `${runId}:${cell.response_id}:${cell.refresh!.dependency_digest}`)
        .sort(),
      needed: cells.some(({ cell }) => cell.refresh?.status === 'needed'),
      failed: currentCells.some(
        (cell) => cell.refresh?.status === 'failed' || cell.refresh?.status === 'cancelled'
      ),
      active: currentCells.some(
        (cell) => OpenPreparedRefreshStatusSchema.safeParse(cell.refresh?.status).success
      ),
    };
  }, [study, pageSelectionKey]);
  const key = JSON.stringify([scopeKey, experiment.id, selection.body, selection.identities]);
  const editable = enabled && isExperimentEditable(experiment) && !study?.over_capacity;

  useEffect(() => {
    if (
      study &&
      selection.currentBody.run_ids.length > 0 &&
      openedPage.current?.key !== pageSelectionKey
    ) {
      openedPage.current = { key: pageSelectionKey, runIds: new Set(selection.body.run_ids) };
    }
    if (
      !editable ||
      !selection.needed ||
      !selection.body.run_ids.length ||
      !selection.body.spec_version_ids.length ||
      issued.current.has(key) ||
      commandRef.current.busy ||
      commandRef.current.pendingRetry
    )
      return;
    issued.current.add(key);
    void commandRef.current.run({
      kind: 'refresh',
      body: selection.body,
      etag: experimentEtag(experiment),
    });
  }, [
    editable,
    key,
    selection,
    experiment,
    command.busy,
    command.pendingRetry,
    pageSelectionKey,
    study,
  ]);

  useEffect(() => {
    if (!study) return;
    const changes: string[] = [];
    for (const row of study.rows)
      for (const cell of row.cells) {
        const identity = `${row.id}:${cell.response_id}`;
        if (
          prior.current.has(identity) &&
          cell.analysis_run_id !== null &&
          prior.current.get(identity) !== cell.analysis_run_id
        )
          changes.push(identity);
        prior.current.set(identity, cell.analysis_run_id);
      }
    if (changes.length) {
      setUpdated((current) => new Set([...current, ...changes]));
      void client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experiment.id, 'response-history'],
      });
      void client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experiment.id, 'summary'],
      });
    }
  }, [study, client, scopeKey, experiment.id]);

  async function resubmit() {
    if (
      !editable ||
      !selection.currentBody.run_ids.length ||
      !selection.currentBody.spec_version_ids.length
    )
      return;
    command.discardPending();
    await command.run({
      kind: 'refresh',
      body: { ...selection.currentBody, retry_failed: true },
      etag: experimentEtag(experiment),
    });
  }
  return {
    command,
    updated,
    failed: selection.failed,
    refreshing: selection.active || command.busy,
    resubmit,
    editable,
  };
}
