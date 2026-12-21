import {
  type ConditionBatch,
  type ConditionKind,
  ConditionPageValuesSchema,
  type DesignBatch,
  type FactorBatch,
  type UnitBatch,
} from '@/lib/validation/experiment-design.schema';
import type { ConditionalGetResult } from '../client';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type Factor = Schemas['FactorRead'];
export type FactorVersion = Schemas['FactorVersionRead'];
export type PlannedUnit = Schemas['PlannedUnitRead'];
export type Condition = Schemas['ConditionRead'];
export type FactorPage = Schemas['FactorListResponse'];
export type PlannedUnitPage = Schemas['UnitListResponse'];
export type DesignCatalogUnit = Pick<
  Schemas['UnitResponse'],
  'id' | 'name' | 'symbol' | 'unit_type' | 'base_unit_id'
>;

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
  ) =>
    requireVersionedPage(
      id,
      await openapiConditional(
        '/api/experiments/{experiment_id}/conditions',
        { params: { path: { experiment_id: id }, query: params } },
        { ...config, params: undefined, schema: ConditionPageValuesSchema }
      )
    ),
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
  controlPreview: (id: string, body: DesignBatch, signal: AbortSignal) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/analysis-plan/control-preview',
      { body, params: { path: { experiment_id: id } } },
      { signal }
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
