import { z } from 'zod';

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
  lastMaintenance: z.string().datetime(),
  nextMaintenance: z.string().datetime(),
  description: z.string().optional(),
});

export const CalibrationRecordSchema = z.object({
  id: z.string().uuid(),
  date: z.string().datetime(),
  performedBy: z.string(),
  result: z.enum(['pass', 'fail', 'adjusted']),
  nextDue: z.string().datetime(),
  notes: z.string().optional(),
});

export const EquipmentSchema = z.object({
  id: z.string().uuid(),
  name: z.string().min(1).max(100),
  type: EquipmentTypeSchema,
  manufacturer: z.string(),
  model: z.string(),
  serialNumber: z.string(),
  status: EquipmentStatusSchema,
  location: z.string(),
  installationDate: z.string().datetime(),
  lastUsed: z.string().datetime().optional(),
  maintenanceSchedule: MaintenanceScheduleSchema.optional(),
  calibrationRecords: z.array(CalibrationRecordSchema).optional(),
  specifications: z.record(z.string(), z.unknown()).optional(),
  notes: z.string().max(1000).optional(),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});

export const EquipmentUsageLogSchema = z.object({
  id: z.string().uuid(),
  equipmentId: z.string().uuid(),
  userId: z.string().uuid(),
  batchId: z.string().optional(),
  startTime: z.string().datetime(),
  endTime: z.string().datetime().optional(),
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
