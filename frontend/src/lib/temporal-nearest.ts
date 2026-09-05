export interface TemporalMatch<T> {
  observation: T | null;
  /** Position of `observation` in the array searched; -1 when there is none. */
  observationIndex: number;
  observationHours: number | null;
  toleranceHours: number;
  withinTolerance: boolean;
}

interface TemporalToleranceInput {
  medianIntervalHours: number | null;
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
  // A series with fewer than two points has no cadence, hence no tolerance.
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
  if (toleranceHours > 0 && observationHours !== null) {
    const previous = observations[observationIndex - 1];
    const next = observations[observationIndex + 1];
    const previousInterval =
      previous === undefined ? null : observationHours - hoursOf(previous);
    const nextInterval = next === undefined ? null : hoursOf(next) - observationHours;
    // The first and last observations have one neighbour, so one interval is the
    // whole local cadence there; treating the missing side as zero blanked the
    // band before a dense-then-sparse plan's final assay.
    const adjacent = [previousInterval, nextInterval].filter(
      (interval): interval is number => interval !== null
    );
    if (adjacent.length > 0 && adjacent.every((interval) => interval > toleranceHours)) {
      effectiveTolerance = Math.min(...adjacent) / 2;
    }
  }

  return {
    observation,
    observationIndex,
    observationHours,
    toleranceHours: effectiveTolerance,
    withinTolerance: observation !== null && distance <= effectiveTolerance,
  };
}
