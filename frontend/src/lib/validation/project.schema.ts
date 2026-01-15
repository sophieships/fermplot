import { z } from 'zod';
import { BatchIdSchema } from './common.schema';

export const ProjectStatusSchema = z.enum([
  'planning',
  'active',
  'on-hold',
  'completed',
  'cancelled',
]);

export const ProjectPrioritySchema = z.enum(['low', 'medium', 'high', 'critical']);

export const ProjectMilestoneSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  description: z.string().optional(),
  targetDate: z.string().datetime(),
  completedDate: z.string().datetime().optional(),
  status: z.enum(['pending', 'in-progress', 'completed', 'missed']),
  deliverables: z.array(z.string()).optional(),
});

export const ProjectSchema = z.object({
  id: z.string().uuid(),
  name: z.string().min(1).max(200),
  code: z.string().regex(/^PRJ-\d{4}-\d{3}$/),
  description: z.string().max(2000),
  status: ProjectStatusSchema,
  priority: ProjectPrioritySchema,
  startDate: z.string().datetime(),
  endDate: z.string().datetime().optional(),
  leaderId: z.string().uuid(),
  teamMemberIds: z.array(z.string().uuid()),
  batchIds: z.array(BatchIdSchema).optional(),
  milestones: z.array(ProjectMilestoneSchema).optional(),
  budget: z
    .object({
      allocated: z.number().positive(),
      spent: z.number().nonnegative(),
      currency: z.string().length(3),
    })
    .optional(),
  tags: z.array(z.string()).optional(),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});

export const DataSetTypeSchema = z.enum(['raw', 'processed', 'analyzed', 'reference']);

export const DataSetSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  description: z.string().optional(),
  type: DataSetTypeSchema,
  projectId: z.string().uuid().optional(),
  batchId: BatchIdSchema.optional(),
  format: z.string(),
  size: z.number().positive(),
  checksum: z.string(),
  metadata: z.record(z.unknown()),
  uploadedBy: z.string().uuid(),
  uploadedAt: z.string().datetime(),
  lastAccessed: z.string().datetime().optional(),
  accessCount: z.number().nonnegative().default(0),
  tags: z.array(z.string()).optional(),
  permissions: z.object({
    public: z.boolean(),
    sharedWith: z.array(z.string().uuid()).optional(),
  }),
});

export const DataQuerySchema = z.object({
  filters: z
    .object({
      type: DataSetTypeSchema.optional(),
      projectId: z.string().uuid().optional(),
      batchId: BatchIdSchema.optional(),
      dateRange: z
        .object({
          start: z.string().datetime(),
          end: z.string().datetime(),
        })
        .optional(),
      tags: z.array(z.string()).optional(),
    })
    .optional(),
  sort: z
    .object({
      field: z.enum(['name', 'uploadedAt', 'size', 'accessCount']),
      order: z.enum(['asc', 'desc']),
    })
    .optional(),
  pagination: z.object({
    page: z.number().positive(),
    limit: z.number().positive().max(100),
  }),
});

export type Project = z.infer<typeof ProjectSchema>;
export type ProjectStatus = z.infer<typeof ProjectStatusSchema>;
export type ProjectPriority = z.infer<typeof ProjectPrioritySchema>;
export type ProjectMilestone = z.infer<typeof ProjectMilestoneSchema>;
export type DataSet = z.infer<typeof DataSetSchema>;
export type DataSetType = z.infer<typeof DataSetTypeSchema>;
export type DataQuery = z.infer<typeof DataQuerySchema>;
