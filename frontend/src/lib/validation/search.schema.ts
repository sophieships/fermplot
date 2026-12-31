import { z } from 'zod';

// `parseSearch` in router.tsx keeps every value a string and a repeated key an array. These
// schemas change no value beyond that: the router writes the validated search back into the
// address bar, so a parsed or defaulted value would rewrite the URL. Pages parse the strings.
const RawSearchSchema = z.union([z.string(), z.array(z.string())]);

/** A key read once: a repeated key reads as its first value, as `URLSearchParams.get` does. */
const SearchValueSchema = RawSearchSchema.transform((value) =>
  typeof value === 'string' ? value : value[0]
).optional();

const SearchValuesSchema = RawSearchSchema.transform((value) => [value].flat()).optional();

export const TokenSearchSchema = z.object({ token: SearchValueSchema });

export const LoginSearchSchema = z.object({
  next: SearchValueSchema,
  oidc: SearchValueSchema,
  expired: SearchValueSchema,
});

const PageSearchSchema = z.object({ page: SearchValueSchema });

export const DataLibrarySearchSchema = PageSearchSchema.extend({
  search: SearchValueSchema,
  ingestion: SearchValueSchema,
});

export const MetricLibrarySearchSchema = z.object({
  metric: SearchValueSchema,
  tab: SearchValueSchema,
  species: SearchValueSchema,
});

const MetricSearchSchema = z.object({
  preset: SearchValueSchema,
  metrics: SearchValueSchema,
  all: SearchValueSchema,
});

export const RunsSearchSchema = z.object({
  ...PageSearchSchema.shape,
  status: SearchValuesSchema,
  strain: SearchValuesSchema,
  medium: SearchValuesSchema,
  strain_medium_match: SearchValueSchema,
  search: SearchValueSchema,
  started_after: SearchValueSchema,
  started_before: SearchValueSchema,
  program: SearchValueSchema,
  site: SearchValueSchema,
  scale_l: SearchValueSchema,
  model: SearchValueSchema,
  tag: SearchValueSchema,
  organism: SearchValueSchema,
  product: SearchValueSchema,
  campaign: SearchValueSchema,
  seed_source: SearchValueSchema,
  experiment_id: SearchValueSchema,
  flagged: SearchValueSchema,
  sort: SearchValueSchema,
  order: SearchValueSchema,
  column: SearchValuesSchema,
});

export type RunsSearch = z.infer<typeof RunsSearchSchema>;

export const RunSearchSchema = z.object({
  ...MetricSearchSchema.shape,
  tab: SearchValueSchema,
  x: SearchValueSchema,
  layout: SearchValueSchema,
  log: SearchValueSchema,
  point: SearchValueSchema,
  invalidated: SearchValueSchema,
  source: SearchValueSchema,
  column: SearchValueSchema,
  row: SearchValueSchema,
});

export const CompareSearchSchema = z.object({
  ...MetricSearchSchema.shape,
  runs: SearchValueSchema,
  group: SearchValueSchema,
  band: SearchValueSchema,
  invalidated: SearchValueSchema,
  align: SearchValueSchema,
  occurrence: SearchValueSchema,
  view: SearchValueSchema,
  units: SearchValueSchema,
  cols: SearchValueSchema,
  snapshot: SearchValueSchema,
});

export const ExperimentsSearchSchema = z.object({
  ...PageSearchSchema.shape,
  search: SearchValueSchema,
  status: SearchValueSchema,
});

export type ExperimentsSearch = z.infer<typeof ExperimentsSearchSchema>;

export const ExperimentSearchSchema = z.object({
  tab: SearchValueSchema,
  effectsCapture: SearchValueSchema,
});

export const UploadSearchSchema = z.object({
  review: SearchValueSchema,
  zone: SearchValueSchema,
  run_id: SearchValueSchema,
  experiment_id: SearchValueSchema,
  unit_id: SearchValueSchema,
});

export const BatchSearchSchema = z.object({
  revision: SearchValuesSchema,
  batch: SearchValuesSchema,
});

export const ProfileRevisionSearchSchema = BatchSearchSchema.pick({ revision: true });
