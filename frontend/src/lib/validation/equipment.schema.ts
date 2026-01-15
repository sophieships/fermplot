import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';

export const EquipmentStatusSchema = z.enum([
  'operational',
  'maintenance',
  'offline',
  'decommissioned',
]);

export const EquipmentTypeSchema = z.enum([
  'bioreactor',
  'centrifuge',
  'chromatography',
  'filter',
  'pump',
  'sensor',
  'analyzer',
  'other',
]);

export const MaintenanceScheduleSchema = z.object({
  frequency: z.enum(['daily', 'weekly', 'monthly', 'quarterly', 'annually']),
  lastMaintenance: DatetimeSchema,
  nextMaintenance: DatetimeSchema,
  description: z.string().optional(),
});

export const CalibrationRecordSchema = z.object({
  id: UuidSchema,
  date: DatetimeSchema,
  performedBy: z.string(),
  result: z.enum(['pass', 'fail', 'adjusted']),
  nextDue: DatetimeSchema,
  notes: z.string().optional(),
});

export const EquipmentSchema = z.object({
  id: UuidSchema,
  name: z.string().min(1).max(100),
  type: EquipmentTypeSchema,
  manufacturer: z.string(),
  model: z.string(),
  serialNumber: z.string(),
  status: EquipmentStatusSchema,
  location: z.string(),
  installationDate: DatetimeSchema,
  lastUsed: DatetimeSchema.optional(),
  maintenanceSchedule: MaintenanceScheduleSchema.optional(),
  calibrationRecords: z.array(CalibrationRecordSchema).optional(),
  specifications: z.record(z.string(), z.unknown()).optional(),
  notes: z.string().max(1000).optional(),
  createdAt: DatetimeSchema,
  updatedAt: DatetimeSchema,
});

export const EquipmentUsageLogSchema = z.object({
  id: UuidSchema,
  equipmentId: UuidSchema,
  userId: UuidSchema,
  batchId: z.string().optional(),
  startTime: DatetimeSchema,
  endTime: DatetimeSchema.optional(),
  purpose: z.string(),
  parameters: z.record(z.string(), z.unknown()).optional(),
  notes: z.string().optional(),
});

export type Equipment = z.infer<typeof EquipmentSchema>;
export type EquipmentStatus = z.infer<typeof EquipmentStatusSchema>;
export type EquipmentType = z.infer<typeof EquipmentTypeSchema>;
export type MaintenanceSchedule = z.infer<typeof MaintenanceScheduleSchema>;
export type CalibrationRecord = z.infer<typeof CalibrationRecordSchema>;
export type EquipmentUsageLog = z.infer<typeof EquipmentUsageLogSchema>;
