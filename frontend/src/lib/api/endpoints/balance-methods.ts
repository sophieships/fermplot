import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type BalanceMethodsRead = Schemas['BalanceMethodsRead'];
export type BalanceMethodOption = Schemas['BalanceMethodOption'];
export type BalanceRoleOption = Schemas['BalanceRoleOption'];
export type EntryRoleOption = Schemas['EntryRoleOption'];
export type ScientificSpecV2Input = Schemas['ScientificSpecV2-Input'];
export type ScientificSpecV2Output = Schemas['ScientificSpecV2-Output'];

export const balanceMethodsAPI = {
  list: (config: RequestConfig = {}) => openapiRequest('get', '/api/balance-methods', {}, config),
};
