// Core exports
export { APIClient, apiClient } from './client';
export type {
  ComparisonData,
  RecentActivity,
  SummaryMetrics,
  TimeSeriesData,
} from './endpoints/analytics';
export { analyticsAPI } from './endpoints/analytics';
// Re-export commonly used types
export type {
  BioprocessFilters,
  CreateBioprocessDTO,
  UpdateBioprocessDTO,
} from './endpoints/bioprocess';

// Endpoint exports
export { bioprocessAPI } from './endpoints/bioprocess';
export type {
  CreateEquipmentDTO,
  LogUsageDTO,
  UpdateEquipmentDTO,
} from './endpoints/equipment';
export { equipmentAPI } from './endpoints/equipment';
export { filesAPI } from './endpoints/files';
export * from './errors';
export {
  type ErrorInterceptor,
  interceptors,
  type RequestInterceptor,
  type ResponseInterceptor,
  setupDefaultInterceptors,
} from './interceptors';
export * from './types';
