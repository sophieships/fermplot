export interface BioprocessRow {
  id: string;
  batchId: string;
  startTime: string;
  endTime: string;
  initialSubstrateConcentration: number; // g/L
  finalProductYield: number; // g/L
  peakCellDensity: number; // OD600
  status: 'Completed' | 'In Progress' | 'Aborted';
  scale: string; // e.g., "Lab (5L)", "Pilot (50L)", "Production (500L)"
}

export const bioprocessData: BioprocessRow[] = [
  {
    id: 'bp001',
    batchId: 'F2023-001',
    startTime: '2023-01-10T08:00:00Z',
    endTime: '2023-01-15T16:30:00Z',
    initialSubstrateConcentration: 20.5,
    finalProductYield: 5.2,
    peakCellDensity: 65.3,
    status: 'Completed',
    scale: 'Lab (5L)',
  },
  {
    id: 'bp002',
    batchId: 'F2023-002',
    startTime: '2023-01-12T10:00:00Z',
    endTime: '2023-01-18T20:00:00Z',
    initialSubstrateConcentration: 22.1,
    finalProductYield: 5.8,
    peakCellDensity: 68.9,
    status: 'Completed',
    scale: 'Lab (5L)',
  },
  {
    id: 'bp003',
    batchId: 'P2023-001',
    startTime: '2023-02-01T09:00:00Z',
    endTime: '2023-02-08T18:00:00Z',
    initialSubstrateConcentration: 25.0,
    finalProductYield: 6.1,
    peakCellDensity: 70.1,
    status: 'Completed',
    scale: 'Pilot (50L)',
  },
  {
    id: 'bp004',
    batchId: 'F2023-003',
    startTime: '2023-02-15T11:00:00Z',
    endTime: '2023-02-20T22:00:00Z',
    initialSubstrateConcentration: 21.0,
    finalProductYield: 5.5,
    peakCellDensity: 66.5,
    status: 'Completed',
    scale: 'Lab (5L)',
  },
  {
    id: 'bp005',
    batchId: 'P2023-002',
    startTime: '2023-03-01T07:00:00Z',
    endTime: '2023-03-05T14:00:00Z',
    initialSubstrateConcentration: 24.5,
    finalProductYield: 4.9, // Lower yield, maybe an issue
    peakCellDensity: 60.2,
    status: 'Aborted',
    scale: 'Pilot (50L)',
  },
  {
    id: 'bp006',
    batchId: 'F2023-004',
    startTime: '2023-03-10T08:30:00Z',
    endTime: '2023-03-15T17:00:00Z',
    initialSubstrateConcentration: 20.0,
    finalProductYield: 5.3,
    peakCellDensity: 67.0,
    status: 'Completed',
    scale: 'Lab (5L)',
  },
  {
    id: 'bp007',
    batchId: 'PR2023-001',
    startTime: '2023-04-01T06:00:00Z',
    endTime: '', // Still in progress
    initialSubstrateConcentration: 30.0,
    finalProductYield: 0, // Not yet determined
    peakCellDensity: 0, // Not yet determined
    status: 'In Progress',
    scale: 'Production (500L)',
  },
];
