export const featureFlags = {
  showPlannedSurfaces: process.env.NEXT_PUBLIC_SHOW_PLANNED_SURFACES === 'true',
} as const;
