import { z } from 'zod';

/** Four axes: `run-time-series-layout.ts` only offsets y3 and y4 into a gutter, and only one of those positions is free. */
export const AxisIdSchema = z.union([z.literal(1), z.literal(2), z.literal(3), z.literal(4)]);

export const PlotLayoutAxisSchema = z.object({
  id: AxisIdSchema,
  unit: z.string().min(1).nullable(),
  // `variable_name` identities, not display names, so a stored layout survives renames.
  variables: z.array(z.string().min(1)),
  mixed: z.boolean().optional(),
});

export const PlotLayoutSchema = z.object({
  axes: z.array(PlotLayoutAxisSchema).max(4),
  hidden: z.array(z.string().min(1)),
});

export type AxisId = z.infer<typeof AxisIdSchema>;
export type PlotLayoutAxis = z.infer<typeof PlotLayoutAxisSchema>;
export type PlotLayout = z.infer<typeof PlotLayoutSchema>;
