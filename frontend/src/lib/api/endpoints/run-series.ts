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
export type RunDataResponse = Omit<WireRunData, 'variables'> & { variables: RunDataVariable[] };

export type RunComparisonSeries = Omit<WireComparisonSeries, 'observation_origins'> & {
  observation_origins: Origins;
};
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

function checkSeries(series: WireVariable | WireComparisonSeries): number {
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

export function decodeRunData(data: WireRunData): RunDataResponse {
  if (!Array.isArray(data?.variables)) malformed('variables must be an array');
  return { ...data, variables: data.variables.map(decodeVariable) };
}

export function decodeComparison(data: WireComparison): RunComparisonResponse {
  if (!Array.isArray(data?.series)) malformed('series must be an array');
  return { ...data, series: data.series.map(decodeComparisonSeries) };
}
