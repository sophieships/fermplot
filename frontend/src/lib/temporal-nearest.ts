export interface TemporalMatch<T> {
  observation: T | null;
  observationHours: number | null;
  toleranceHours: number;
  withinTolerance: boolean;
}

interface TemporalToleranceInput {
  medianIntervalHours: number | null | undefined;
  downsampled: boolean;
  hours: readonly number[];
  maxPoints: number;
}

export function temporalToleranceHours({
  medianIntervalHours,
  downsampled,
  hours,
  maxPoints,
}: TemporalToleranceInput): number {
  const cadenceTolerance = (medianIntervalHours ?? 0) / 2;
  if (!downsampled || hours.length < 2) return cadenceTolerance;

  const bucketCount = Math.floor((maxPoints - 2) / 2);
  if (bucketCount < 1) return cadenceTolerance;
  const bucketWidth = (hours[hours.length - 1] - hours[0]) / bucketCount;
  return Math.max(cadenceTolerance, bucketWidth / 2);
}

export function nearestTemporalObservation<T>(
  observations: readonly T[],
  cursorHours: number,
  toleranceHours: number,
  hoursOf: (observation: T) => number
): TemporalMatch<T> {
  let observation: T | null = null;
  let observationHours: number | null = null;
  let observationIndex = -1;
  let distance = Number.POSITIVE_INFINITY;

  for (const [index, candidate] of observations.entries()) {
    const candidateHours = hoursOf(candidate);
    if (!Number.isFinite(candidateHours)) continue;
    const candidateDistance = Math.abs(candidateHours - cursorHours);
    if (candidateDistance < distance) {
      observation = candidate;
      observationHours = candidateHours;
      observationIndex = index;
      distance = candidateDistance;
    }
  }

  let effectiveTolerance = toleranceHours;
  if (toleranceHours > 0 && observationHours !== null && observationIndex > 0) {
    const previousHours = hoursOf(observations[observationIndex - 1]);
    const next = observations[observationIndex + 1];
    const nextHours = next === undefined ? null : hoursOf(next);
    const previousInterval = observationHours - previousHours;
    const nextInterval = nextHours === null ? 0 : nextHours - observationHours;
    if (previousInterval > toleranceHours && nextInterval > toleranceHours) {
      effectiveTolerance = Math.min(previousInterval, nextInterval) / 2;
    }
  }

  return {
    observation,
    observationHours,
    toleranceHours: effectiveTolerance,
    withinTolerance: observation !== null && distance <= effectiveTolerance,
  };
}
