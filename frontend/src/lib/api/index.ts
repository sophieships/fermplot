// Core exports
export { apiClient, APIClient } from './client';
export * from './errors';
export * from './types';
export { 
  interceptors, 
  setupDefaultInterceptors,
  type RequestInterceptor,
  type ResponseInterceptor,
  type ErrorInterceptor,
} from './interceptors';

// Endpoint exports
export { bioprocessAPI } from './endpoints/bioprocess';
export { analyticsAPI } from './endpoints/analytics';
export { equipmentAPI } from './endpoints/equipment';
export { filesAPI } from './endpoints/files';

// Re-export commonly used types
export type {
  CreateBioprocessDTO,
  UpdateBioprocessDTO,
  BioprocessFilters,
} from './endpoints/bioprocess';

export type {
  TimeSeriesData,
  SummaryMetrics,
  RecentActivity,
  ComparisonData,
} from './endpoints/analytics';

export type {
  CreateEquipmentDTO,
  UpdateEquipmentDTO,
  LogUsageDTO,
} from './endpoints/equipment';