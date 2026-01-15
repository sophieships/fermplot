import { z } from 'zod';

export const DateRangeSchema = z
  .object({
    start: z.string().datetime(),
    end: z.string().datetime(),
  })
  .refine((data) => new Date(data.end) >= new Date(data.start), {
    message: 'End date must be on or after start date',
    path: ['end'],
  });

export const PaginationSchema = z.object({
  page: z.number().int().positive(),
  pageSize: z.number().int().positive().max(100),
  total: z.number().int().nonnegative(),
});

export const QualitySchema = z.enum(['good', 'suspect', 'bad']);

export const BatchIdSchema = z
  .string()
  .regex(/^BATCH-\d{4}-\d{3}$/, 'Invalid batch ID format. Expected: BATCH-YYYY-NNN');

export type DateRange = z.infer<typeof DateRangeSchema>;
export type Pagination = z.infer<typeof PaginationSchema>;
export type Quality = z.infer<typeof QualitySchema>;
export type BatchId = z.infer<typeof BatchIdSchema>;
