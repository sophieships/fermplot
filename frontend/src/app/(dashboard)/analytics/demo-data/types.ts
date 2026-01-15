export interface BioprocessRow {
  id: string;
  batchId: string;
  startTime: string;
  endTime: string;
  initialSubstrateConcentration: number;
  finalProductYield: number;
  peakCellDensity: number;
  status: 'Completed' | 'In Progress' | 'Aborted';
  scale: string;
}
