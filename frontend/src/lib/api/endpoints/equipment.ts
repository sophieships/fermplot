// ⚠️ PLACEHOLDER — NOT BACKED BY PRODUCTION API. Do not extend without implementing the backend first.
// Intentionally excluded from frontend/src/lib/api/index.ts.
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

const EquipmentListSchema = z.array(EquipmentSchema);
const UsageLogListSchema = z.array(EquipmentUsageLogSchema);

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

export const equipmentAPI = {
  list: (filters?: { type?: Equipment['type']; status?: EquipmentStatus; location?: string }) =>
    apiClient.get<Equipment[]>('/equipment', {
      params: filters,
      schema: EquipmentListSchema,
    }),

  get: (id: string) =>
    apiClient.get<Equipment>(`/equipment/${id}`, {
      schema: EquipmentSchema,
    }),

  create: (data: CreateEquipmentDTO) =>
    apiClient.post<Equipment>('/equipment', data, {
      schema: EquipmentSchema,
    }),

  update: (id: string, data: UpdateEquipmentDTO) =>
    apiClient.patch<Equipment>(`/equipment/${id}`, data, {
      schema: EquipmentSchema,
    }),

  delete: (id: string) => apiClient.delete<{ success: boolean }>(`/equipment/${id}`),

  updateStatus: (id: string, status: EquipmentStatus) =>
    apiClient.patch<Equipment>(
      `/equipment/${id}/status`,
      { status },
      {
        schema: EquipmentSchema,
      }
    ),

  logUsage: (data: LogUsageDTO) =>
    apiClient.post<EquipmentUsageLog>('/equipment/usage', data, {
      schema: EquipmentUsageLogSchema,
    }),

  endUsage: (usageLogId: string, endTime: string) =>
    apiClient.patch<EquipmentUsageLog>(
      `/equipment/usage/${usageLogId}/end`,
      { endTime },
      { schema: EquipmentUsageLogSchema }
    ),

  getUsageHistory: (
    equipmentId: string,
    params?: { startDate?: string; endDate?: string; limit?: number }
  ) =>
    apiClient.get<EquipmentUsageLog[]>(`/equipment/${equipmentId}/usage`, {
      params,
      schema: UsageLogListSchema,
    }),

  addCalibration: (equipmentId: string, record: Omit<CalibrationRecord, 'id'>) =>
    apiClient.post<Equipment>(`/equipment/${equipmentId}/calibration`, record, {
      schema: EquipmentSchema,
    }),

  getMaintenanceSchedule: (params?: { dueWithinDays?: number; status?: EquipmentStatus }) =>
    apiClient.get<
      Array<{
        equipment: Equipment;
        nextMaintenance: string;
        daysUntilDue: number;
        isOverdue: boolean;
      }>
    >('/equipment/maintenance/schedule', { params }),

  completeMaintenance: (
    equipmentId: string,
    data: { performedBy: string; notes?: string; nextDue: string }
  ) =>
    apiClient.post<Equipment>(`/equipment/${equipmentId}/maintenance/complete`, data, {
      schema: EquipmentSchema,
    }),

  checkAvailability: (params: { equipmentIds: string[]; startTime: string; endTime: string }) =>
    apiClient.post<Record<string, boolean>>('/equipment/availability', params),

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
