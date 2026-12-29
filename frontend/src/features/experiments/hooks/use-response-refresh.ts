import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { OpenPreparedRefreshStatusSchema } from '@/lib/validation/prepared-study.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useResponseJobCommand } from './use-response-jobs';

function refreshBatches(
  rows: PreparedStudy['rows'],
  versions: ReadonlyMap<string, string>,
  retry: boolean
) {
  const batches = new Map<
    string,
    { run_ids: string[]; spec_version_ids: string[]; identities: string[] }
  >();
  for (const row of rows) {
    const pairs = row.cells.flatMap(({ response_id, refresh }) => {
      const version = versions.get(response_id);
      const eligible = retry
        ? refresh?.status === 'failed' || refresh?.status === 'cancelled'
        : refresh?.status === 'needed';
      return refresh && version && eligible ? [[version, refresh.dependency_digest]] : [];
    });
    if (!pairs.length) continue;
    const spec_version_ids = pairs.map(([version]) => version).sort();
    const key = JSON.stringify(spec_version_ids);
    const batch = batches.get(key) ?? { run_ids: [], spec_version_ids, identities: [] };
    batch.run_ids.push(row.id);
    batch.identities.push(...pairs.map(([version, digest]) => `${row.id}:${version}:${digest}`));
    batches.set(key, batch);
  }
  return [...batches.values()].map(({ run_ids, spec_version_ids, identities }) => ({
    body: { run_ids: run_ids.sort(), spec_version_ids },
    identities: identities.sort(),
  }));
}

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
    const versions = new Map(
      study?.responses.map(({ id, spec_version_id }) => [id, spec_version_id])
    );
    return {
      runIds: rows.map((row) => row.id),
      needed: refreshBatches(rows, versions, false),
      failed: refreshBatches(currentRows, versions, true),
      active: currentCells.some(
        (cell) => OpenPreparedRefreshStatusSchema.safeParse(cell.refresh?.status).success
      ),
    };
  }, [study, pageSelectionKey]);
  const editable = enabled && isExperimentEditable(experiment) && !study?.over_capacity;

  useEffect(() => {
    if (study && selection.runIds.length > 0 && openedPage.current?.key !== pageSelectionKey) {
      openedPage.current = { key: pageSelectionKey, runIds: new Set(selection.runIds) };
    }
    if (!editable || commandRef.current.busy || commandRef.current.pendingRetry) return;
    for (const { body, identities } of selection.needed) {
      const key = JSON.stringify([scopeKey, experiment.id, body, identities]);
      if (issued.current.has(key)) continue;
      issued.current.add(key);
      void commandRef.current.run({ kind: 'refresh', body, etag: experimentEtag(experiment) });
      break;
    }
  }, [
    editable,
    scopeKey,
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
      // Invalidation alone joins a first read still in flight, whose answer predates the refresh.
      // `resetQueries` would also drop the selected response and any open dialog.
      const effects = { queryKey: ['experiment', scopeKey, experiment.id, 'effects'] };
      void client.cancelQueries(effects).then(() => client.invalidateQueries(effects));
    }
  }, [study, client, scopeKey, experiment.id]);

  async function resubmit() {
    if (!editable || !selection.failed.length) return;
    command.discardPending();
    for (const { body } of selection.failed) {
      const accepted = await command.run({
        kind: 'refresh',
        body: { ...body, retry_failed: true },
        etag: experimentEtag(experiment),
      });
      if (!accepted) break;
    }
  }
  return {
    command,
    updated,
    failed: selection.failed.length > 0,
    refreshing: selection.active || command.busy,
    resubmit,
    editable,
  };
}
