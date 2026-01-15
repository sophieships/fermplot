export enum RunStatus {
  PENDING = 'pending',
  RUNNING = 'running',
  COMPLETED = 'completed',
  FAILED = 'failed',
  ABORTED = 'aborted',
}

export enum CellLineType {
  CHO_K1 = 'CHO-K1',
  CHO_DG44 = 'CHO-DG44',
  CHO_S = 'CHO-S',
  HEK293 = 'HEK293',
  NS0 = 'NS0',
  SP20 = 'SP2/0',
  VERO = 'Vero',
  OTHER = 'Other',
}

export enum ProcessControlType {
  AUTOMATED = 'automated',
  MANUAL = 'manual',
  SEMI_AUTOMATED = 'semi-automated',
}

/** UI display categories for measurement grouping (not backend classification). */
export enum MeasurementCategory {
  OPTICAL = 'optical',
  MASS = 'mass',
  DISSOLVED_GAS = 'dissolved_gas',
  FEED = 'feed',
  ENVIRONMENTAL = 'environmental',
  PRODUCTIVITY = 'productivity',
}

export interface Duration {
  days: number;
  hours: number;
  minutes: number;
}

export interface MeasurementValue {
  timeHours: number;
  value: number;
  unit: string;
  quality?: 'good' | 'suspect' | 'bad';
}

export interface Measurement {
  id: string;
  code: string;
  displayName: string;
  category: MeasurementCategory;
  values: MeasurementValue[];
  latestValue?: number;
  unit: string;
  subMeasurements?: Measurement[];
  isExpanded?: boolean;
}

export interface Run {
  id: string;
  runNumber: string;
  experimentId: string;
  experimentName: string;
  status: RunStatus;
  startTime: Date;
  endTime?: Date;
  duration: Duration;
  cellLine: CellLineType;
  processControl: ProcessControlType;
  vesselVolume: number;
  measurements: Measurement[];
  metadata?: {
    operator?: string;
    notes?: string;
    tags?: string[];
  };
}

export interface Experiment {
  id: string;
  name: string;
  description?: string;
  runCount: number;
  startDate: Date;
  endDate?: Date;
  protocol?: string;
}

export interface RunsFilterState {
  status: RunStatus | 'all';
  cellLine: CellLineType | 'all';
  processControl: ProcessControlType | 'all';
  searchQuery: string;
  experimentId?: string;
  dateRange?: {
    start: Date;
    end: Date;
  };
}

export type GroupingOption = 'experiment' | 'cellLine' | 'status' | 'none';

export interface ExportOptions {
  format: 'csv' | 'json';
  includeMetadata: boolean;
  includeMeasurements: boolean;
  measurementCodes?: string[];
}
