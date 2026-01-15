import { z } from 'zod';

export const BioprocessDemoRowSchema = z.object({
  id: z.string(),
  batchId: z.string(),
  startTime: z.string().datetime(),
  endTime: z.union([z.string().datetime(), z.literal('')]),
  initialSubstrateConcentration: z.number(),
  finalProductYield: z.number(),
  peakCellDensity: z.number(),
  status: z.enum(['Completed', 'In Progress', 'Aborted']),
  scale: z.string(),
});

export const BioprocessDemoDataSchema = z.array(BioprocessDemoRowSchema);

export type BioprocessDemoRow = z.infer<typeof BioprocessDemoRowSchema>;
