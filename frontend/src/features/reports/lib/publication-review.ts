import type { ArtifactMaterializationRead } from '@/lib/validation/artifacts.schema';
import type { BoardDetail } from '@/lib/validation/boards.schema';
import type { ReportPublishRequest } from '@/lib/validation/reports.schema';

export function coherenceByItem(
  materializations: readonly ArtifactMaterializationRead[]
): string[][] {
  const observations = new Map<string, Map<string, Set<number>>>();
  function record(identity: string, revision: unknown, index: number) {
    const versions = observations.get(identity) ?? new Map<string, Set<number>>();
    const value = String(revision);
    const indices = versions.get(value) ?? new Set<number>();
    indices.add(index);
    versions.set(value, indices);
    observations.set(identity, versions);
  }
  materializations.forEach((materialization, index) => {
    for (const edge of materialization.input_manifest.dependencies) {
      if (edge.edge_kind === 'run' || edge.edge_kind === 'response_result')
        record(`Run ${edge.run_id}`, edge.data_revision, index);
      if (edge.edge_kind === 'experiment')
        record(`Study ${edge.experiment_id}`, edge.context_revision, index);
      if (edge.edge_kind === 'response_result')
        record(`Response ${edge.response_id}`, edge.spec_version_id, index);
      if (edge.catalogue_epoch !== null) record('Catalogue', edge.catalogue_epoch, index);
    }
  });
  const conflicts: string[][] = materializations.map(() => []);
  for (const [identity, versions] of observations) {
    if (versions.size > 1)
      for (const indices of versions.values())
        for (const index of indices) conflicts[index].push(identity);
  }
  return conflicts;
}

export function publicationRequest(
  board: BoardDetail,
  materials: readonly ArtifactMaterializationRead[]
): ReportPublishRequest {
  return {
    title: board.board.title,
    mode: 'document',
    items: board.items.map((item, index) => ({
      item_key: item.item_key,
      artifact_id: item.artifact_id,
      version_id: materials[index].version_id,
      materialization_id: item.materialization_id,
      caption: item.caption,
      layout: { width: 'full', page_break_before: false },
      citations: item.citations.map(({ evidence_item_key, materialization_id }) => ({
        evidence_item_key,
        materialization_id,
      })),
    })),
    acknowledgements: { narrative: true, sources_and_quality: true, warnings: true, pins: true },
  };
}
