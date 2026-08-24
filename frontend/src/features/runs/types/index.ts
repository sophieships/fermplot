export enum RunStatus {
  PENDING = 'pending',
  RUNNING = 'running',
  COMPLETED = 'completed',
  FAILED = 'failed',
  ABORTED = 'aborted',
  // The two statuses the backend actually writes that this enum did not carry. Every run
  // schema is a `z.nativeEnum(RunStatus)` (`runs.schema.ts`), so a status missing here is
  // not a cosmetic gap — it fails the parse and takes the whole response with it.
  //
  // `draft` is `runs.status`'s server default (`backend/app/models/domain.py:1420`) and a
  // status `RunPatchStatusSchema` may set, so a run could carry it and be unreadable.
  // `archived` is what DELETE /runs/{id} sets (`ARCHIVED_RUN_STATUS`,
  // `backend/app/schemas/runs.py:33`); without it the restore banner could never render
  // the run it exists for, and `?status=archived` could not be requested at all.
  DRAFT = 'draft',
  ARCHIVED = 'archived',
}

export interface RunView {
  id: string;
  name: string;
  status: RunStatus;
  timezone?: string;
  startTime?: Date;
  endTime?: Date;
  createdAt: Date | undefined;
  experimentId?: string;
  program?: string;
  site?: string;
  scaleL?: number;
  organism?: string;
  product?: string;
  modelKey?: string;
  operationMode?: string;
  anomalyProfile?: string;
  campaign?: string;
  seed?: number;
  tags: string[];
  /** Elapsed hours, however the server was able to derive them; absent when unknown. */
  durationHours?: number;
}

export interface RunsFilterState {
  status: RunStatus | 'all';
  searchQuery: string;
  program: string;
  site: string;
  /**
   * One scale bucket from the `scale_l` facet, held as the string the select round-trips
   * and sent as equal `scale_l_min`/`scale_l_max` bounds -- the list endpoint filters
   * scale by range, while the facet reports the four discrete values the corpus uses.
   *
   * Optional for the same reason organism/product/campaign are: existing
   * `RunsFilterState` literals stay valid.
   */
  scaleL?: string;
  modelKey: string;
  anomalyProfile: string;
  tag: string;
  // Discovery facets the command palette deep-links into. The property name doubles as
  // the `/runs?<name>=` param (see initialFilters in ../hooks/use-runs-filters.ts), which
  // is what lets the palette build those links without a field→param table. Optional so
  // that existing RunsFilterState literals stay valid; every producer here sets them.
  organism?: string;
  product?: string;
  campaign?: string;
  /**
   * The experiment whose runs the list is restricted to, deep-linked from run detail as
   * `/runs?experiment_id=<uuid>`.
   *
   * The property name is deliberately not the param name here: `experiment_id` is what the
   * backend filter and `RunsListParams` already call it, so the state key stays camelCase
   * and the mapping is explicit — the same split `modelKey`/`model` and
   * `anomalyProfile`/`anomaly` already have.
   */
  experimentId?: string;
}

export type GroupingOption = 'experiment' | 'status' | 'none';

export interface ExportOptions {
  format: 'csv' | 'json';
}
