/**
 * The first-run path through fermPlot.
 *
 * Shared so the runs empty state and the help dialog cannot drift apart: both are
 * the same promise made to a user who has not uploaded anything yet.
 */
export const ONBOARDING_STEPS = [
  'Upload a CSV export from your bioreactor',
  'Review detected variables and mappings',
  'Plot, compare and analyse',
] as const;
