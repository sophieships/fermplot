import { z } from 'zod';
import { BatchIdSchema, DatetimeSchema, UuidSchema } from './common.schema';

export const ProjectStatusSchema = z.enum([
  'planning',
  'active',
  'on-hold',
  'completed',
  'cancelled',
]);

export const ProjectPrioritySchema = z.enum(['low', 'medium', 'high', 'critical']);

export const ProjectMilestoneSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  description: z.string().optional(),
  targetDate: DatetimeSchema,
  completedDate: DatetimeSchema.optional(),
  status: z.enum(['pending', 'in-progress', 'completed', 'missed']),
  deliverables: z.array(z.string()).optional(),
});

const BudgetSchema = z.object({
  allocated: z.number().positive(),
  spent: z.number().nonnegative(),
  currency: z.string().length(3),
});

export const ProjectSchema = z.object({
  id: UuidSchema,
  name: z.string().min(1).max(200),
  code: z.string().regex(/^PRJ-\d{4}-\d{3}$/),
  description: z.string().max(2000),
  status: ProjectStatusSchema,
  priority: ProjectPrioritySchema,
  startDate: DatetimeSchema,
  endDate: DatetimeSchema.optional(),
  leaderId: UuidSchema,
  teamMemberIds: z.array(UuidSchema),
  batchIds: z.array(BatchIdSchema).optional(),
  milestones: z.array(ProjectMilestoneSchema).optional(),
  budget: BudgetSchema.optional(),
  tags: z.array(z.string()).optional(),
  createdAt: DatetimeSchema,
  updatedAt: DatetimeSchema,
});

export const DataSetTypeSchema = z.enum(['raw', 'processed', 'analyzed', 'reference']);

export const DataSetSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  description: z.string().optional(),
  type: DataSetTypeSchema,
  projectId: UuidSchema.optional(),
  batchId: BatchIdSchema.optional(),
  format: z.string(),
  size: z.number().positive(),
  checksum: z.string(),
  metadata: z.record(z.unknown()),
  uploadedBy: UuidSchema,
  uploadedAt: DatetimeSchema,
  lastAccessed: DatetimeSchema.optional(),
  accessCount: z.number().nonnegative().default(0),
  tags: z.array(z.string()).optional(),
  permissions: z.object({
    public: z.boolean(),
    sharedWith: z.array(UuidSchema).optional(),
  }),
});

const DataQueryFiltersSchema = z.object({
  type: DataSetTypeSchema.optional(),
  projectId: UuidSchema.optional(),
  batchId: BatchIdSchema.optional(),
  dateRange: z.object({ start: DatetimeSchema, end: DatetimeSchema }).optional(),
  tags: z.array(z.string()).optional(),
});

const SortSchema = z.object({
  field: z.enum(['name', 'uploadedAt', 'size', 'accessCount']),
  order: z.enum(['asc', 'desc']),
});

export const DataQuerySchema = z.object({
  filters: DataQueryFiltersSchema.optional(),
  sort: SortSchema.optional(),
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
