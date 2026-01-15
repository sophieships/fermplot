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
