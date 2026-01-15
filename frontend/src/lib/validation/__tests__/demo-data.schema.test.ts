import { describe, expect, it } from 'vitest';
import demoData from '@/app/(dashboard)/analytics/demo-data/bioprocess-data.json';
import { BioprocessDemoDataSchema, BioprocessDemoRowSchema } from '../demo-data.schema';

describe('Demo Data Schema', () => {
  describe('BioprocessDemoRowSchema', () => {
    it('should validate a complete demo row', () => {
      const validRow = {
        id: 'bp001',
        batchId: 'F2023-001',
        startTime: '2023-01-10T08:00:00Z',
        endTime: '2023-01-15T16:30:00Z',
        initialSubstrateConcentration: 20.5,
        finalProductYield: 5.2,
        peakCellDensity: 65.3,
        status: 'Completed',
        scale: 'Lab (5L)',
      };
      expect(() => BioprocessDemoRowSchema.parse(validRow)).not.toThrow();
    });

    it('should validate in-progress rows with empty endTime', () => {
      const inProgressRow = {
        id: 'bp007',
        batchId: 'PR2023-001',
        startTime: '2023-04-01T06:00:00Z',
        endTime: '',
        initialSubstrateConcentration: 30.0,
        finalProductYield: 0,
        peakCellDensity: 0,
        status: 'In Progress',
        scale: 'Production (500L)',
      };
      expect(() => BioprocessDemoRowSchema.parse(inProgressRow)).not.toThrow();
    });

    it('should validate all status values', () => {
      const statuses = ['Completed', 'In Progress', 'Aborted'];
      statuses.forEach((status) => {
        const row = {
          id: 'bp001',
          batchId: 'F2023-001',
          startTime: '2023-01-10T08:00:00Z',
          endTime: '2023-01-15T16:30:00Z',
          initialSubstrateConcentration: 20.5,
          finalProductYield: 5.2,
          peakCellDensity: 65.3,
          status,
          scale: 'Lab (5L)',
        };
        expect(() => BioprocessDemoRowSchema.parse(row)).not.toThrow();
      });
    });

    it('should reject invalid status values', () => {
      const invalidRow = {
        id: 'bp001',
        batchId: 'F2023-001',
        startTime: '2023-01-10T08:00:00Z',
        endTime: '2023-01-15T16:30:00Z',
        initialSubstrateConcentration: 20.5,
        finalProductYield: 5.2,
        peakCellDensity: 65.3,
        status: 'Failed', // Not in the enum
        scale: 'Lab (5L)',
      };
      expect(() => BioprocessDemoRowSchema.parse(invalidRow)).toThrow();
    });
  });

  describe('BioprocessDemoDataSchema', () => {
    it('should validate an array of demo rows', () => {
      const validData = [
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
      ];
      expect(() => BioprocessDemoDataSchema.parse(validData)).not.toThrow();
    });

    it('should validate the actual demo data file', () => {
      expect(() => BioprocessDemoDataSchema.parse(demoData)).not.toThrow();
    });

    it('should reject non-array data', () => {
      expect(() => BioprocessDemoDataSchema.parse({})).toThrow();
      expect(() => BioprocessDemoDataSchema.parse('not an array')).toThrow();
      expect(() => BioprocessDemoDataSchema.parse(null)).toThrow();
    });

    it('should reject arrays with invalid items', () => {
      const invalidData = [
        {
          id: 'bp001',
          batchId: 'F2023-001',
          // Missing required fields
        },
      ];
      expect(() => BioprocessDemoDataSchema.parse(invalidData)).toThrow();
    });
  });
});
