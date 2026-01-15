import { describe, expect, it } from 'vitest';
import demoData from '@/app/(dashboard)/analytics/demo-data/bioprocess-data.json';
import { BioprocessDemoDataSchema, BioprocessDemoRowSchema } from '../demo-data.schema';
import { validDemoRow } from './fixtures';

describe('Demo Data Schema', () => {
  describe('BioprocessDemoRowSchema', () => {
    it('should validate a complete demo row', () => {
      expect(() => BioprocessDemoRowSchema.parse(validDemoRow)).not.toThrow();
    });

    it('should validate in-progress rows with empty endTime', () => {
      const inProgressRow = {
        ...validDemoRow,
        id: 'bp007',
        batchId: 'PR2023-001',
        startTime: '2023-04-01T06:00:00Z',
        endTime: '',
        finalProductYield: 0,
        peakCellDensity: 0,
        status: 'In Progress' as const,
        scale: 'Production (500L)',
      };
      expect(() => BioprocessDemoRowSchema.parse(inProgressRow)).not.toThrow();
    });

    it('should validate all status values', () => {
      const statuses = ['Completed', 'In Progress', 'Aborted'] as const;
      statuses.forEach((status) => {
        expect(() => BioprocessDemoRowSchema.parse({ ...validDemoRow, status })).not.toThrow();
      });
    });

    it('should reject invalid status values', () => {
      expect(() => BioprocessDemoRowSchema.parse({ ...validDemoRow, status: 'Failed' })).toThrow();
    });
  });

  describe('BioprocessDemoDataSchema', () => {
    it('should validate an array of demo rows', () => {
      const validData = [validDemoRow, { ...validDemoRow, id: 'bp002', batchId: 'F2023-002' }];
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
      const invalidData = [{ id: 'bp001', batchId: 'F2023-001' }];
      expect(() => BioprocessDemoDataSchema.parse(invalidData)).toThrow();
    });
  });
});
