import { z } from 'zod';

// Backend classification, not the UI grouping (`runs/types/index.ts` MeasurementCategory).
export const MeasurementCategorySchema = z.enum([
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
]);
