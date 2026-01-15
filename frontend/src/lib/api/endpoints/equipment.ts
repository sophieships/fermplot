import { z } from 'zod';
import {
  type CalibrationRecord,
  type Equipment,
  EquipmentSchema,
  type EquipmentStatus,
  type EquipmentUsageLog,
  EquipmentUsageLogSchema,
  type MaintenanceSchedule,
} from '@/lib/validation/equipment.schema';
import { apiClient } from '../client';

// Response schemas
const EquipmentListSchema = z.array(EquipmentSchema);
const UsageLogListSchema = z.array(EquipmentUsageLogSchema);

// Request DTOs
export interface CreateEquipmentDTO {
  name: string;
  type: Equipment['type'];
  manufacturer: string;
  model: string;
  serialNumber: string;
  location: string;
  installationDate: string;
  maintenanceSchedule?: MaintenanceSchedule;
  specifications?: Record<string, unknown>;
  notes?: string;
}

export interface UpdateEquipmentDTO {
  name?: string;
  status?: EquipmentStatus;
  location?: string;
  maintenanceSchedule?: MaintenanceSchedule;
  notes?: string;
}

export interface LogUsageDTO {
  equipmentId: string;
  userId: string;
  batchId?: string;
  startTime: string;
  purpose: string;
  parameters?: Record<string, unknown>;
  notes?: string;
}

// API endpoints
export const equipmentAPI = {
  // List all equipment
  list: (filters?: { type?: Equipment['type']; status?: EquipmentStatus; location?: string }) =>
    apiClient.get<Equipment[]>('/equipment', {
      params: filters,
      schema: EquipmentListSchema,
    }),

  // Get single equipment
  get: (id: string) =>
    apiClient.get<Equipment>(`/equipment/${id}`, {
      schema: EquipmentSchema,
    }),

  // Create new equipment
  create: (data: CreateEquipmentDTO) =>
    apiClient.post<Equipment>('/equipment', data, {
      schema: EquipmentSchema,
    }),

  // Update equipment
  update: (id: string, data: UpdateEquipmentDTO) =>
    apiClient.patch<Equipment>(`/equipment/${id}`, data, {
      schema: EquipmentSchema,
    }),

  // Delete equipment
  delete: (id: string) => apiClient.delete<{ success: boolean }>(`/equipment/${id}`),

  // Update equipment status
  updateStatus: (id: string, status: EquipmentStatus) =>
    apiClient.patch<Equipment>(
      `/equipment/${id}/status`,
      { status },
      {
        schema: EquipmentSchema,
      }
    ),

  // Log equipment usage
  logUsage: (data: LogUsageDTO) =>
    apiClient.post<EquipmentUsageLog>('/equipment/usage', data, {
      schema: EquipmentUsageLogSchema,
    }),

  // End equipment usage
  endUsage: (usageLogId: string, endTime: string) =>
    apiClient.patch<EquipmentUsageLog>(
      `/equipment/usage/${usageLogId}/end`,
      { endTime },
      { schema: EquipmentUsageLogSchema }
    ),

  // Get usage history
  getUsageHistory: (
    equipmentId: string,
    params?: {
      startDate?: string;
      endDate?: string;
      limit?: number;
    }
  ) =>
    apiClient.get<EquipmentUsageLog[]>(`/equipment/${equipmentId}/usage`, {
      params,
      schema: UsageLogListSchema,
    }),

  // Add calibration record
  addCalibration: (equipmentId: string, record: Omit<CalibrationRecord, 'id'>) =>
    apiClient.post<Equipment>(`/equipment/${equipmentId}/calibration`, record, {
      schema: EquipmentSchema,
    }),

  // Get maintenance schedule
  getMaintenanceSchedule: (params?: { dueWithinDays?: number; status?: EquipmentStatus }) =>
    apiClient.get<
      Array<{
        equipment: Equipment;
        nextMaintenance: string;
        daysUntilDue: number;
        isOverdue: boolean;
      }>
    >('/equipment/maintenance/schedule', { params }),

  // Complete maintenance
  completeMaintenance: (
    equipmentId: string,
    data: {
      performedBy: string;
      notes?: string;
      nextDue: string;
    }
  ) =>
    apiClient.post<Equipment>(`/equipment/${equipmentId}/maintenance/complete`, data, {
      schema: EquipmentSchema,
    }),

  // Get equipment availability
  checkAvailability: (params: { equipmentIds: string[]; startTime: string; endTime: string }) =>
    apiClient.post<Record<string, boolean>>('/equipment/availability', params),

  // Get equipment statistics
  getStatistics: (equipmentId: string) =>
    apiClient.get<{
      totalUsageHours: number;
      averageUsagePerWeek: number;
      utilizationRate: number;
      maintenanceCompliance: number;
      lastUsed: string;
      mostFrequentUser: { id: string; name: string };
    }>(`/equipment/${equipmentId}/statistics`),
};
