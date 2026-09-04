import { describe, expect, it, vi } from 'vitest';
import { nearestTemporalObservation, temporalToleranceHours } from '../temporal-nearest';

describe('temporalToleranceHours', () => {
  it('uses half the server cadence for an undecimated series', () => {
    expect(
      temporalToleranceHours({
        medianIntervalHours: 6,
        downsampled: false,
        hours: [0, 6, 12],
        maxPoints: 10,
      })
    ).toBe(3);
  });

  it('widens to half the selector bucket width after decimation', () => {
    expect(
      temporalToleranceHours({
        medianIntervalHours: 1,
        downsampled: true,
        hours: [0, 100],
        maxPoints: 10,
      })
    ).toBe(12.5);
  });
});

describe('nearestTemporalObservation', () => {
  it('scans sorted observations without sorting and keeps the earlier tie', () => {
    const sort = vi.spyOn(Array.prototype, 'sort');
    const observations = [
      { hours: 48, value: 4.2 },
      { hours: 54, value: 5.1 },
    ];

    const match = nearestTemporalObservation(observations, 51, 3, (point) => point.hours);

    expect(sort).not.toHaveBeenCalled();
    expect(match).toMatchObject({
      observation: observations[0],
      observationHours: 48,
      toleranceHours: 3,
      withinTolerance: true,
    });
    sort.mockRestore();
  });

  it('uses local cadence to resolve the sparse tail of an assay schedule', () => {
    const observations = [0, 1, 2, 26, 50, 74].map((hours) => ({ hours }));

    expect(nearestTemporalObservation(observations, 60, 0.5, (point) => point.hours)).toMatchObject(
      {
        observationHours: 50,
        toleranceHours: 12,
        withinTolerance: true,
      }
    );
  });

  it('resolves the band before a final assay from its one adjacent interval', () => {
    const observations = [0, 1, 2, 26, 50, 74].map((hours) => ({ hours }));

    expect(nearestTemporalObservation(observations, 68, 0.5, (point) => point.hours)).toMatchObject(
      {
        observationHours: 74,
        toleranceHours: 12,
        withinTolerance: true,
      }
    );
  });

  it('resolves the band after a first observation from its one adjacent interval', () => {
    const observations = [0, 24, 48].map((hours) => ({ hours }));

    expect(nearestTemporalObservation(observations, 10, 0.5, (point) => point.hours)).toMatchObject(
      {
        observationHours: 0,
        toleranceHours: 12,
        withinTolerance: true,
      }
    );
  });

  it('does not widen beside a one-sided outage', () => {
    const observations = [0, 1, 7].map((hours) => ({ hours }));

    expect(nearestTemporalObservation(observations, 4, 0.5, (point) => point.hours)).toMatchObject({
      observationHours: 1,
      toleranceHours: 0.5,
      withinTolerance: false,
    });
  });
});
