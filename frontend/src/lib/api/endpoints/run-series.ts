import type { components } from '../generated/openapi';

type Schemas = components['schemas'];
type WireRunData = Schemas['RunDataResponse'];
type WireComparison = Schemas['RunComparisonResponse'];
type WireVariable = Schemas['RunDataVariable'];
type WireComparisonSeries = Schemas['RunComparisonSeries'];
type Origins = Extract<WireVariable['observation_origins'], unknown[]>;
type Quality = Extract<WireVariable['qualities'], unknown[]>[number];
type BreakReason = WireVariable['breaks'][number][1];

export type RunDataVariable = Omit<WireVariable, 'observation_origins' | 'qualities' | 'breaks'> & {
  observation_origins: Origins;
  qualities: Quality[];
  gap_after: boolean[];
  gap_reasons: (BreakReason | null)[];
};
export type RunAssayResult = Pick<
  Schemas['AssayResultRead'],
  | 'descriptor'
  | 'acquisition_id'
  | 'metric_code'
  | 'metric_display_name'
  | 'canonical_status'
  | 'unit_symbol'
  | 'id'
  | 'sample_id'
  | 'observation_origin'
  | 'value_numeric'
  | 'canonical_value_numeric'
  | 'quality'
  | 'censoring'
> &
  Pick<Schemas['RunAssayPlotGroup'], 'display_only_reason'>;

export type RunDataResponse = Omit<
  WireRunData,
  | 'variables'
  | 'assay_results'
  | 'assay_censored_results'
  | 'reported_assays'
  | 'reported_variables'
> & {
  variables: RunDataVariable[];
  reported_variables?: RunDataVariable[];
  reported_assays?: RunAssayResult[];
  assay_results: RunAssayResult[];
  assay_censored_results: RunAssayResult[];
};

export type RunComparisonSeries = Omit<WireComparisonSeries, 'observation_origins'> & {
  observation_origins: Origins;
};
export type RunComparisonAssaySeries = Schemas['RunComparisonAssaySeries'];
export type RunComparisonResponse = Omit<WireComparison, 'series'> & {
  series: RunComparisonSeries[];
};

function malformed(detail: string): never {
  throw new Error(`Malformed run series response: ${detail}`);
}

function checkColumns(pointCount: number, columns: Record<string, readonly unknown[]>) {
  for (const [column, data] of Object.entries(columns)) {
    if (!Array.isArray(data) || data.length !== pointCount) {
      malformed(`${column} must contain ${pointCount} points`);
    }
  }
}

function checkSeries(
  series: WireVariable | WireComparisonSeries | RunComparisonAssaySeries
): number {
  if (!Array.isArray(series?.times)) malformed('times must be a point column');
  const count = series.times.length;
  if (
    !Number.isSafeInteger(series.original_point_count) ||
    series.original_point_count < count ||
    series.downsampled !== series.original_point_count > count
  ) {
    malformed('original_point_count and downsampled must agree with times');
  }
  checkColumns(count, { values: series.values });
  return count;
}

function rowIndexIsValid(index: number): boolean {
  return Number.isSafeInteger(index) && index >= 0;
}

function decodeOrigins(origins: WireVariable['observation_origins'], count: number): Origins {
  if (Array.isArray(origins)) {
    checkColumns(count, { observation_origins: origins });
    for (const origin of origins) {
      if (!origin || (origin.kind === 'source_cell' && !rowIndexIsValid(origin.row_index))) {
        malformed('observation_origins contains an invalid row index');
      }
    }
    return origins;
  }
  if (
    origins?.kind !== 'source_cell' ||
    typeof origins.data_source_id !== 'string' ||
    typeof origins.column_name !== 'string'
  ) {
    malformed('observation_origins must be an origin array or a source-cell column');
  }
  const { row_steps, kind, data_source_id, column_name } = origins;
  checkColumns(count, { row_steps });
  let rowIndex = 0;
  return row_steps.map((step) => {
    rowIndex += step;
    if (!Number.isSafeInteger(step) || !rowIndexIsValid(rowIndex)) {
      malformed('row_steps decodes to an invalid row index');
    }
    return { kind, data_source_id, row_index: rowIndex, column_name };
  });
}

function decodeVariable(variable: WireVariable): RunDataVariable {
  const count = checkSeries(variable);
  const { observation_origins, qualities, breaks, ...series } = variable;
  if (
    !Array.isArray(qualities) &&
    qualities !== 'good' &&
    qualities !== 'suspect' &&
    qualities !== 'bad'
  ) {
    malformed('qualities must be a quality value or a point column');
  }
  const qualityColumn = Array.isArray(qualities)
    ? qualities
    : Array<Quality>(count).fill(qualities);
  checkColumns(count, { qualities: qualityColumn });

  const gapReasons = Array<BreakReason | null>(count).fill(null);
  let previous = -1;
  if (!Array.isArray(breaks)) malformed('breaks must be an array');
  for (const entry of breaks) {
    if (!Array.isArray(entry) || entry.length !== 2)
      malformed('breaks must contain index-reason pairs');
    const [index, reason] = entry;
    if (
      !Number.isSafeInteger(index) ||
      index <= previous ||
      index >= count - 1 ||
      (reason !== 'cadence' && reason !== 'source_unavailable')
    ) {
      malformed('breaks must name a reason at increasing indexes before the last point');
    }
    gapReasons[index] = reason;
    previous = index;
  }

  return {
    ...series,
    observation_origins: decodeOrigins(observation_origins, count),
    qualities: qualityColumn,
    gap_after: gapReasons.map((reason) => reason !== null),
    gap_reasons: gapReasons,
  };
}

function decodeComparisonSeries(series: WireComparisonSeries): RunComparisonSeries {
  const count = checkSeries(series);
  checkColumns(count, {
    qualities: series.qualities,
    gap_after: series.gap_after,
    source_time_hours: series.source_time_hours,
    timestamps: series.timestamps,
  });
  return { ...series, observation_origins: decodeOrigins(series.observation_origins, count) };
}

function decodeComparisonAssaySeries(series: RunComparisonAssaySeries): RunComparisonAssaySeries {
  checkColumns(checkSeries(series), {
    sample_ids: series.sample_ids,
    sample_codes: series.sample_codes,
    sample_names: series.sample_names,
    observation_origins: series.observation_origins,
    source_time_hours: series.source_time_hours,
    timestamps: series.timestamps,
    qualities: series.qualities,
  });
  return series;
}

function decodeAssays(groups: WireRunData['assay_results'], total: number): RunAssayResult[] {
  if (!Array.isArray(groups) || !Number.isSafeInteger(total) || total < 0) {
    malformed('assay groups must be an array with a non-negative result total');
  }
  const rows = new Map<number, RunAssayResult>();
  for (const group of groups) {
    if (!Array.isArray(group?.positions) || group.positions.length === 0) {
      malformed('each assay group must have result positions');
    }
    const {
      positions,
      ids,
      sample_ids,
      observation_origins,
      reported_values,
      canonical_values,
      qualities,
      censoring,
      ...common
    } = group;
    checkColumns(positions.length, {
      ids,
      sample_ids,
      observation_origins,
      reported_values,
      canonical_values,
      qualities,
      censoring,
    });
    for (const [index, position] of positions.entries()) {
      if (!Number.isSafeInteger(position) || position < 0 || rows.has(position)) {
        malformed('assay result positions must be distinct non-negative integers');
      }
      rows.set(position, {
        ...common,
        id: ids[index],
        sample_id: sample_ids[index],
        observation_origin: observation_origins[index],
        value_numeric: reported_values[index],
        canonical_value_numeric: canonical_values[index],
        quality: qualities[index],
        censoring: censoring[index],
      });
    }
  }
  if (rows.size > total)
    malformed('assay result total cannot be smaller than the returned results');

  return Array.from({ length: rows.size }, (_, position) => {
    const result = rows.get(position);
    if (!result) malformed('assay result positions must fill the returned lane');
    return result;
  });
}

export function decodeRunData(data: WireRunData): RunDataResponse {
  if (!Array.isArray(data?.variables)) malformed('variables must be an array');
  const { reported_variables, reported_assays, ...snapshot } = data;
  return {
    ...snapshot,
    variables: data.variables.map(decodeVariable),
    ...(reported_variables && {
      reported_variables: reported_variables.map(decodeVariable),
    }),
    ...(reported_assays && {
      reported_assays: decodeAssays(reported_assays, data.reported_assay_total ?? 0),
    }),
    assay_results: decodeAssays(data.assay_results, data.assay_result_total),
    assay_censored_results: decodeAssays(data.assay_censored_results, data.assay_censored_total),
  };
}

export function decodeComparison(data: WireComparison): RunComparisonResponse {
  const omitsMembers = data?.request?.group_by === 'treatment' && !data.request.include_members;
  if (!Array.isArray(data?.series) && !(omitsMembers && data.series === undefined))
    malformed('series must be an array');
  const { assay_series, series, ...comparison } = data;
  if (assay_series !== undefined && !Array.isArray(assay_series))
    malformed('assay_series must be an array');
  if (
    comparison.request?.group_by === 'treatment' ||
    comparison.treatment_grids !== undefined ||
    comparison.treatment_series !== undefined ||
    comparison.treatments !== undefined
  ) {
    checkTreatmentColumns(comparison);
  }
  return {
    ...comparison,
    series: (series ?? []).map(decodeComparisonSeries),
    ...(assay_series && { assay_series: assay_series.map(decodeComparisonAssaySeries) }),
  };
}

function checkTreatmentColumns({
  treatments,
  treatment_grids,
  treatment_series,
}: Omit<WireComparison, 'series'>) {
  if (
    !Array.isArray(treatments) ||
    !Array.isArray(treatment_grids) ||
    !Array.isArray(treatment_series)
  ) {
    malformed('treatments, treatment_grids and treatment_series must be arrays');
  }
  const treatmentIds = new Set(treatments.map(({ id }) => id));
  const sizes = new Map<string, number>();
  for (const grid of treatment_grids) {
    if (!Array.isArray(grid?.times)) malformed('treatment grid times must be a point column');
    if (sizes.has(grid.panel_id)) malformed('treatment grids must have distinct panel IDs');
    sizes.set(grid.panel_id, grid.times.length);
  }
  for (const line of treatment_series) {
    const count = sizes.get(line?.panel_id);
    if (count === undefined || !treatmentIds.has(line.treatment_id)) {
      malformed('each treatment line must reference a treatment and a panel grid');
    }
    checkColumns(count, { n: line.n, mean: line.mean, sd: line.sd, min: line.min, max: line.max });
  }
}
