import { z } from 'zod';

/**
 * Four assignable Y axes, matching the legacy Dash app. The cap is a layout
 * constraint, not a preference: the domain/position table in
 * `run-time-series-layout.ts` only offsets y3 and y4 into a gutter, and only
 * one of those positions is free.
 */
export const AxisIdSchema = z.union([z.literal(1), z.literal(2), z.literal(3), z.literal(4)]);

export const PlotLayoutAxisSchema = z.object({
  id: AxisIdSchema,
  /** Unit the axis was opened for; kept even when `mixed`, so the picker can show it. */
  unit: z.string().min(1).nullable(),
  /** `variable_name` identities, not display names, so a stored layout survives renames. */
  variables: z.array(z.string().min(1)),
  /** Set when units beyond the fourth were folded in and the axis no longer has one scale. */
  mixed: z.boolean().optional(),
});

export const PlotLayoutSchema = z.object({
  axes: z.array(PlotLayoutAxisSchema).max(4),
  hidden: z.array(z.string().min(1)),
});

export type AxisId = z.infer<typeof AxisIdSchema>;
export type PlotLayoutAxis = z.infer<typeof PlotLayoutAxisSchema>;
export type PlotLayout = z.infer<typeof PlotLayoutSchema>;
