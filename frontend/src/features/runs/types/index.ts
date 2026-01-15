// Run status options matching typical bioprocess workflows
export enum RunStatus {
  PENDING = 'pending',
  RUNNING = 'running',
  COMPLETED = 'completed',
  FAILED = 'failed',
  ABORTED = 'aborted',
}

// Common cell lines used in bioprocess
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

// Process control modes
export enum ProcessControlType {
  AUTOMATED = 'automated',
  MANUAL = 'manual',
  SEMI_AUTOMATED = 'semi-automated',
}

/**
 * UI display categories for measurement grouping in the runs table.
 * Used for visual organization, NOT for backend metric classification.
 * @see metrics.schema.ts MeasurementCategorySchema for backend API categories
 */
export enum MeasurementCategory {
  OPTICAL = 'optical',
  MASS = 'mass',
  DISSOLVED_GAS = 'dissolved_gas',
  FEED = 'feed',
  ENVIRONMENTAL = 'environmental',
  PRODUCTIVITY = 'productivity',
}

// Duration type for run times
export interface Duration {
  days: number;
  hours: number;
  minutes: number;
}

// Single measurement value
export interface MeasurementValue {
  timeHours: number;
  value: number;
  unit: string;
  quality?: 'good' | 'suspect' | 'bad';
}

// Measurement with potential sub-measurements (hierarchical)
export interface Measurement {
  id: string;
  code: string; // Maps to measurement_types.code from DB
  displayName: string;
  category: MeasurementCategory;
  values: MeasurementValue[];
  latestValue?: number;
  unit: string;
  subMeasurements?: Measurement[]; // For nested display
  isExpanded?: boolean; // UI state for expandable rows
}

// Main run interface
export interface Run {
  id: string;
  runNumber: string; // Format: "BPR-2024-XXX" (BioProcess Run)
  experimentId: string;
  experimentName: string;
  status: RunStatus;
  startTime: Date;
  endTime?: Date;
  duration: Duration;
  cellLine: CellLineType;
  processControl: ProcessControlType;
  vesselVolume: number; // in Liters
  measurements: Measurement[];
  metadata?: {
    operator?: string;
    notes?: string;
    tags?: string[];
  };
}

// Experiment grouping
export interface Experiment {
  id: string;
  name: string;
  description?: string;
  runCount: number;
  startDate: Date;
  endDate?: Date;
  protocol?: string;
}

// Filter state for UI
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

// Grouping options for table
export type GroupingOption = 'experiment' | 'cellLine' | 'status' | 'none';

// Export configuration
export interface ExportOptions {
  format: 'csv' | 'json';
  includeMetadata: boolean;
  includeMeasurements: boolean;
  measurementCodes?: string[]; // Specific measurements to include
}
