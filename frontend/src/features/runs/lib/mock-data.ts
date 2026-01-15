import {
  CellLineType,
  type Duration,
  type Experiment,
  type Measurement,
  MeasurementCategory,
  type MeasurementValue,
  ProcessControlType,
  type Run,
  RunStatus,
} from '../types';

// Helper to generate run numbers
function generateRunNumber(index: number): string {
  const year = 2024;
  const paddedIndex = String(index).padStart(3, '0');
  return `BPR-${year}-${paddedIndex}`;
}

// Helper to generate random duration
function generateDuration(): Duration {
  const totalHours = 150 + Math.random() * 100; // 150-250 hours typical fermentation
  const days = Math.floor(totalHours / 24);
  const hours = Math.floor(totalHours % 24);
  const minutes = Math.floor(Math.random() * 60);
  return { days, hours, minutes };
}

// Helper to generate time series data
function generateTimeSeriesData(
  startHour: number,
  endHour: number,
  interval: number,
  baseValue: number,
  variability: number
): MeasurementValue[] {
  const values: MeasurementValue[] = [];
  for (let hour = startHour; hour <= endHour; hour += interval) {
    const variation = (Math.random() - 0.5) * variability;
    values.push({
      timeHours: hour,
      value: Math.max(0, baseValue + variation), // Ensure non-negative values
      unit: '', // Will be set by parent
      quality: Math.random() > 0.95 ? 'suspect' : 'good',
    });
  }
  return values;
}

// Generate measurements based on DB schema measurement_types
function generateMeasurements(runDurationHours: number): Measurement[] {
  return [
    {
      id: 'meas-1',
      code: 'od_600',
      displayName: 'Optical Density (600nm)',
      category: MeasurementCategory.OPTICAL,
      unit: 'OD',
      latestValue: 45.2 + Math.random() * 10,
      values: generateTimeSeriesData(0, runDurationHours, 4, 20, 15), // Every 4 hours
      subMeasurements: [],
    },
    {
      id: 'meas-2',
      code: 'do',
      displayName: 'Dissolved Oxygen',
      category: MeasurementCategory.DISSOLVED_GAS,
      unit: '%',
      latestValue: 40 + Math.random() * 20,
      values: generateTimeSeriesData(0, runDurationHours, 1, 50, 10), // Every hour
      subMeasurements: [
        {
          id: 'meas-2-1',
          code: 'do_setpoint',
          displayName: 'DO Setpoint',
          category: MeasurementCategory.DISSOLVED_GAS,
          unit: '%',
          latestValue: 50,
          values: generateTimeSeriesData(0, runDurationHours, 1, 50, 2),
        },
        {
          id: 'meas-2-2',
          code: 'do_cascade',
          displayName: 'DO Cascade Mode',
          category: MeasurementCategory.DISSOLVED_GAS,
          unit: '',
          latestValue: 1,
          values: [],
        },
      ],
    },
    {
      id: 'meas-3',
      code: 'glucose',
      displayName: 'Glucose Concentration',
      category: MeasurementCategory.FEED,
      unit: 'g/L',
      latestValue: 2.5 + Math.random() * 2,
      values: generateTimeSeriesData(0, runDurationHours, 12, 8, 4), // Every 12 hours
      subMeasurements: [
        {
          id: 'meas-3-1',
          code: 'glucose_delivered',
          displayName: 'Glucose Delivered',
          category: MeasurementCategory.FEED,
          unit: 'kg',
          latestValue: 12.5 + Math.random() * 5,
          values: generateTimeSeriesData(0, runDurationHours, 1, 0.1, 0.05),
        },
      ],
    },
    {
      id: 'meas-4',
      code: 'ph',
      displayName: 'pH',
      category: MeasurementCategory.ENVIRONMENTAL,
      unit: '',
      latestValue: 6.8 + Math.random() * 0.4,
      values: generateTimeSeriesData(0, runDurationHours, 1, 7.0, 0.2),
      subMeasurements: [],
    },
    {
      id: 'meas-5',
      code: 'temperature',
      displayName: 'Temperature',
      category: MeasurementCategory.ENVIRONMENTAL,
      unit: '°C',
      latestValue: 36.5 + Math.random() * 0.5,
      values: generateTimeSeriesData(0, runDurationHours, 1, 37, 0.3),
      subMeasurements: [],
    },
    {
      id: 'meas-6',
      code: 'agitation',
      displayName: 'Agitation Rate',
      category: MeasurementCategory.ENVIRONMENTAL,
      unit: 'RPM',
      latestValue: 150 + Math.random() * 50,
      values: generateTimeSeriesData(0, runDurationHours, 1, 175, 25),
      subMeasurements: [],
    },
    {
      id: 'meas-7',
      code: 'dry_cell_weight',
      displayName: 'Biomass Concentration',
      category: MeasurementCategory.MASS,
      unit: 'g/L',
      latestValue: 35 + Math.random() * 15,
      values: generateTimeSeriesData(0, runDurationHours, 12, 20, 10),
      subMeasurements: [],
    },
    {
      id: 'meas-8',
      code: 'product_concentration',
      displayName: 'Product Titer',
      category: MeasurementCategory.PRODUCTIVITY,
      unit: 'g/L',
      latestValue: 5.2 + Math.random() * 2,
      values: generateTimeSeriesData(0, runDurationHours, 24, 3, 1.5), // Daily samples
      subMeasurements: [
        {
          id: 'meas-8-1',
          code: 'productivity',
          displayName: 'Volumetric Productivity',
          category: MeasurementCategory.PRODUCTIVITY,
          unit: 'g/L/h',
          latestValue: 0.026 + Math.random() * 0.01,
          values: generateTimeSeriesData(0, runDurationHours, 24, 0.025, 0.008),
        },
        {
          id: 'meas-8-2',
          code: 'specific_productivity',
          displayName: 'Specific Productivity',
          category: MeasurementCategory.PRODUCTIVITY,
          unit: 'pg/cell/day',
          latestValue: 25 + Math.random() * 10,
          values: generateTimeSeriesData(0, runDurationHours, 24, 30, 8),
        },
      ],
    },
  ];
}

// Generate experiments
export function generateMockExperiments(): Experiment[] {
  return [
    {
      id: 'exp-1',
      name: 'mAb Production Optimization Study',
      description: 'Optimization of monoclonal antibody production in CHO cells',
      runCount: 12,
      startDate: new Date('2024-01-15'),
      endDate: new Date('2024-02-28'),
      protocol: 'PROT-2024-001',
    },
    {
      id: 'exp-2',
      name: 'Fed-Batch Media Comparison',
      description: 'Comparing three different feed media formulations',
      runCount: 9,
      startDate: new Date('2024-03-01'),
      endDate: new Date('2024-03-20'),
      protocol: 'PROT-2024-002',
    },
    {
      id: 'exp-3',
      name: 'Scale-Up Validation',
      description: 'Validation of process scale from 50L to 500L',
      runCount: 6,
      startDate: new Date('2024-03-21'),
      endDate: undefined, // Still ongoing
      protocol: 'PROT-2024-003',
    },
  ];
}

// Generate mock runs
export function generateMockRuns(): Run[] {
  const runs: Run[] = [];
  const experiments = generateMockExperiments();
  const cellLines = [
    CellLineType.CHO_K1,
    CellLineType.CHO_DG44,
    CellLineType.CHO_S,
    CellLineType.HEK293,
  ];
  const processControls = [ProcessControlType.AUTOMATED, ProcessControlType.SEMI_AUTOMATED];

  let runIndex = 1;

  // Generate runs for each experiment
  experiments.forEach((exp, expIndex) => {
    const runCount = exp.runCount;

    for (let i = 0; i < runCount; i++) {
      const startTime = new Date(exp.startDate);
      startTime.setDate(startTime.getDate() + i * 2); // Stagger starts by 2 days

      const duration = generateDuration();
      const totalHours = duration.days * 24 + duration.hours;

      const endTime = new Date(startTime);
      endTime.setHours(endTime.getHours() + totalHours);

      // Determine status based on dates
      let status: RunStatus;
      const now = new Date();
      if (endTime < now) {
        status = Math.random() > 0.1 ? RunStatus.COMPLETED : RunStatus.FAILED;
      } else if (startTime < now) {
        status = RunStatus.RUNNING;
      } else {
        status = RunStatus.PENDING;
      }

      runs.push({
        id: `run-${runIndex}`,
        runNumber: generateRunNumber(runIndex),
        experimentId: exp.id,
        experimentName: exp.name,
        status,
        startTime,
        endTime:
          status === RunStatus.COMPLETED || status === RunStatus.FAILED ? endTime : undefined,
        duration,
        cellLine: cellLines[expIndex % cellLines.length],
        processControl: processControls[i % processControls.length],
        vesselVolume: expIndex === 2 ? 500 : 50, // Scale-up experiment uses 500L
        measurements: generateMeasurements(totalHours),
        metadata: {
          operator: `Operator ${(i % 3) + 1}`,
          notes: i % 4 === 0 ? 'Feed pump calibration performed pre-run' : undefined,
          tags: i % 2 === 0 ? ['validation', 'GMP'] : ['development'],
        },
      });

      runIndex++;
    }
  });

  return runs;
}

// Export main data fetching function
export async function getMockRunsData(): Promise<{
  runs: Run[];
  experiments: Experiment[];
}> {
  // Simulate API delay
  await new Promise((resolve) => setTimeout(resolve, 500));

  return {
    runs: generateMockRuns(),
    experiments: generateMockExperiments(),
  };
}

// Helper function to format duration for display
export function formatDuration(duration: Duration): string {
  return `${duration.days}d ${duration.hours}h ${duration.minutes}m`;
}

// Helper to get display color for status
export function getStatusColor(status: RunStatus): string {
  switch (status) {
    case RunStatus.COMPLETED:
      return 'text-green-600 bg-green-100 dark:text-green-400 dark:bg-green-900';
    case RunStatus.RUNNING:
      return 'text-blue-600 bg-blue-100 dark:text-blue-400 dark:bg-blue-900';
    case RunStatus.FAILED:
      return 'text-red-600 bg-red-100 dark:text-red-400 dark:bg-red-900';
    case RunStatus.ABORTED:
      return 'text-orange-600 bg-orange-100 dark:text-orange-400 dark:bg-orange-900';
    default:
      return 'text-gray-600 bg-gray-100 dark:text-gray-400 dark:bg-gray-900';
  }
}
