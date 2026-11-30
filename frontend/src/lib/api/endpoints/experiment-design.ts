import type { z } from 'zod';
import {
  type ConditionBatch,
  type ConditionKind,
  ConditionReadValuesSchema,
  type FactorBatch,
  type UnitBatch,
} from '@/lib/validation/experiment-design.schema';
import type { ConditionalGetResult } from '../client';
import { ValidationError } from '../errors';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type VersionedDesign<T> = { data: T; etag: string };
type DesignPageParams = { offset?: number; limit?: number; include_retired?: boolean };
type DesignUnitPageParams = DesignPageParams & {
  unit_id?: string;
  unit_ids?: readonly string[];
};

export function requireVersionedPage<T>(
  id: string,
  response: ConditionalGetResult<T>,
  message = 'The design response did not include a current experiment revision.'
): VersionedDesign<T> {
  if (
    response.notModified ||
    !response.etag ||
    !new RegExp(`^"experiment:${id}:(0|[1-9][0-9]*)"$`).test(response.etag)
  ) {
    throw new ValidationError(message, null);
  }
  return { data: response.data, etag: response.etag };
}

export async function readVersionedPage<T>(
  id: string,
  resource: 'responses',
  schema: z.ZodSchema<T>,
  config: RequestConfig
): Promise<VersionedDesign<T>> {
  const response = await openapiConditional(
    `/api/experiments/{experiment_id}/${resource}`,
    { params: { path: { experiment_id: id } } },
    { ...config, schema }
  );
  // The transport applies the caller's schema before returning the page.
  return requireVersionedPage(id, response as ConditionalGetResult<T>);
}

type SaveArgs = [
  ...edit: ['factors', FactorBatch] | ['design-units', UnitBatch] | ['conditions', ConditionBatch],
  key: string,
  etag: string,
  config?: RequestConfig,
];

export const experimentDesignAPI = {
  factors: async (id: string, params: DesignPageParams = {}, config: RequestConfig = {}) =>
    requireVersionedPage(
      id,
      await openapiConditional(
        '/api/experiments/{experiment_id}/factors',
        { params: { path: { experiment_id: id }, query: params } },
        { ...config, params: undefined }
      )
    ),
  units: async (id: string, params: DesignUnitPageParams = {}, config: RequestConfig = {}) =>
    requireVersionedPage(
      id,
      await openapiConditional(
        '/api/experiments/{experiment_id}/design-units',
        {
          params: {
            path: { experiment_id: id },
            query: { ...params, unit_ids: params.unit_ids?.slice() },
          },
        },
        { ...config, params: undefined }
      )
    ),
  conditions: async (
    id: string,
    params: {
      unit_id?: string;
      factor_id?: string;
      kind?: ConditionKind;
      limit?: number;
      offset?: number;
    },
    config: RequestConfig = {}
  ) => {
    const page = requireVersionedPage(
      id,
      await openapiConditional(
        '/api/experiments/{experiment_id}/conditions',
        { params: { path: { experiment_id: id }, query: params } },
        { ...config, params: undefined }
      )
    );
    const assignments = page.data.assignments.map((assignment) => {
      const values = ConditionReadValuesSchema.safeParse(assignment);
      if (!values.success) throw new ValidationError('Response validation failed', values.error);
      return { ...assignment, ...values.data };
    });
    return { ...page, data: { ...page.data, assignments } };
  },
  catalogUnits: (config: RequestConfig = {}) =>
    openapiRequest('get', '/api/units', {}, config).then((units) =>
      units.map(({ id, name, symbol, unit_type, base_unit_id }) => ({
        id,
        name,
        symbol,
        unit_type,
        base_unit_id,
      }))
    ),
  save: (id: string, ...[resource, body, key, etag, config = {}]: SaveArgs) => {
    const params = {
      path: { experiment_id: id },
      header: { 'Idempotency-Key': key, 'If-Match': etag },
    };
    const request = { ...config, headers: undefined };
    switch (resource) {
      case 'factors':
        return openapiRequest(
          'put',
          '/api/experiments/{experiment_id}/factors',
          { body, params },
          request
        );
      case 'design-units':
        return openapiRequest(
          'put',
          '/api/experiments/{experiment_id}/design-units',
          { body, params },
          request
        );
      case 'conditions':
        return openapiRequest(
          'put',
          '/api/experiments/{experiment_id}/conditions',
          { body, params },
          request
        );
    }
  },
};
