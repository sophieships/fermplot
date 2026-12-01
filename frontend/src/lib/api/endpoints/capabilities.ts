import { z } from 'zod';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type SessionCapabilities = components['schemas']['SessionCapabilities'];

const ProjectionVersionSchema = z.looseObject({ schema_version: z.literal(1) });

export const capabilitiesAPI = {
  get: (config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/capabilities',
      { cache: 'no-store' },
      { ...config, schema: ProjectionVersionSchema }
    ),
};
