import type { z } from 'zod';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';
import {
  FactorPageSchema,
  PlannedUnitPageSchema,
  ConditionPageSchema,
  DesignCatalogSchema,
  type FactorPage,
  type PlannedUnitPage,
  type ConditionPage,
  type DesignCatalogUnit,
  type DesignBatch,
  type ConditionKind,
} from '@/lib/validation/experiment-design.schema';
import { ExperimentReceiptSchema } from '@/lib/validation/experiments.schema';

export type DesignResource = 'factors' | 'design-units' | 'conditions';
export type VersionedResource = DesignResource | 'responses';
export type VersionedDesign<T> = { data: T; etag: string };
export type DesignPageParams = { offset?: number; limit?: number; include_retired?: boolean };
export type DesignUnitPageParams = DesignPageParams & {
  unit_id?: string;
  unit_ids?: readonly string[];
};

/** A study page read with the ETag that proves which experiment revision it belongs to. */
export async function readVersionedPage<T>(
  id: string,
  resource: VersionedResource,
  schema: z.ZodSchema<T>,
  config: RequestConfig
): Promise<VersionedDesign<T>> {
  const response = await apiClient.getConditional<T>(
    `/experiments/${encodeURIComponent(id)}/${resource}`,
    { ...config, schema }
  );
  if (
    response.notModified ||
    !response.etag ||
    !new RegExp(`^"experiment:${id}:(0|[1-9][0-9]*)"$`).test(response.etag)
  ) {
    throw new ValidationError(
      'The design response did not include a current study revision.',
      null
    );
  }
  return { data: response.data, etag: response.etag };
}
export const experimentDesignAPI = {
  factors: (id: string, params: DesignPageParams = {}, config: RequestConfig = {}) =>
    readVersionedPage<FactorPage>(id, 'factors', FactorPageSchema, { ...config, params }),
  units: (id: string, params: DesignUnitPageParams = {}, config: RequestConfig = {}) =>
    readVersionedPage<PlannedUnitPage>(id, 'design-units', PlannedUnitPageSchema, {
      ...config,
      params,
    }),
  conditions: (
    id: string,
    params: {
      unit_id?: string;
      factor_id?: string;
      kind?: ConditionKind;
      limit?: number;
      offset?: number;
    },
    config: RequestConfig = {}
  ) =>
    readVersionedPage<ConditionPage>(id, 'conditions', ConditionPageSchema, { ...config, params }),
  catalogUnits: (config: RequestConfig = {}) =>
    apiClient.get<DesignCatalogUnit[]>('/units', { ...config, schema: DesignCatalogSchema }),
  save: (
    id: string,
    resource: DesignResource,
    body: DesignBatch,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.put<z.infer<typeof ExperimentReceiptSchema>>(
      `/experiments/${encodeURIComponent(id)}/${resource}`,
      body,
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: ExperimentReceiptSchema,
      }
    ),
};
