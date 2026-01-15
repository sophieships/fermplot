import { describe, expect, it } from 'vitest';
import {
  BioprocessBatchSchema,
  BioprocessMetadataSchema,
  BioprocessRowSchema,
  BioreactorTypeSchema,
  ProcessPhaseSchema,
} from '../bioprocess.schema';

describe('Bioprocess Schemas', () => {
  describe('BioreactorTypeSchema', () => {
    it('should validate all bioreactor types', () => {
      expect(() => BioreactorTypeSchema.parse('stirred-tank')).not.toThrow();
      expect(() => BioreactorTypeSchema.parse('airlift')).not.toThrow();
      expect(() => BioreactorTypeSchema.parse('bubble-column')).not.toThrow();
      expect(() => BioreactorTypeSchema.parse('membrane')).not.toThrow();
    });

    it('should reject invalid bioreactor types', () => {
      expect(() => BioreactorTypeSchema.parse('flask')).toThrow();
      expect(() => BioreactorTypeSchema.parse('')).toThrow();
    });
  });

  describe('ProcessPhaseSchema', () => {
    it('should validate all process phases', () => {
      const phases = ['inoculation', 'growth', 'production', 'harvest', 'complete'];
      phases.forEach((phase) => {
        expect(() => ProcessPhaseSchema.parse(phase)).not.toThrow();
      });
    });

    it('should reject invalid phases', () => {
      expect(() => ProcessPhaseSchema.parse('preparation')).toThrow();
      expect(() => ProcessPhaseSchema.parse('in-progress')).toThrow();
    });
  });

  describe('BioprocessMetadataSchema', () => {
    it('should validate complete metadata', () => {
      const validMetadata = {
        organism: 'E. coli',
        productName: 'Insulin',
        targetProduct: 'Human Insulin',
        mediaType: 'LB Medium',
        temperature: 37,
        pH: 7.2,
        dissolvedOxygen: 40,
      };
      expect(() => BioprocessMetadataSchema.parse(validMetadata)).not.toThrow();
    });

    it('should reject invalid temperature values', () => {
      const invalidMetadata = {
        organism: 'E. coli',
        productName: 'Insulin',
        targetProduct: 'Human Insulin',
        mediaType: 'LB Medium',
        temperature: 101, // Over 100
        pH: 7.2,
        dissolvedOxygen: 40,
      };
      expect(() => BioprocessMetadataSchema.parse(invalidMetadata)).toThrow();
    });

    it('should reject invalid pH values', () => {
      const invalidMetadata = {
        organism: 'E. coli',
        productName: 'Insulin',
        targetProduct: 'Human Insulin',
        mediaType: 'LB Medium',
        temperature: 37,
        pH: 15, // Over 14
        dissolvedOxygen: 40,
      };
      expect(() => BioprocessMetadataSchema.parse(invalidMetadata)).toThrow();
    });

    it('should reject invalid dissolved oxygen values', () => {
      const invalidMetadata = {
        organism: 'E. coli',
        productName: 'Insulin',
        targetProduct: 'Human Insulin',
        mediaType: 'LB Medium',
        temperature: 37,
        pH: 7.2,
        dissolvedOxygen: 101, // Over 100
      };
      expect(() => BioprocessMetadataSchema.parse(invalidMetadata)).toThrow();
    });
  });

  describe('BioprocessBatchSchema', () => {
    it('should validate a complete batch', () => {
      const validBatch = {
        id: 'BATCH-2023-001',
        name: 'Test Batch',
        bioreactorType: 'stirred-tank',
        phase: 'production',
        startDate: '2023-01-01T00:00:00Z',
        metadata: {
          organism: 'E. coli',
          productName: 'Insulin',
          targetProduct: 'Human Insulin',
          mediaType: 'LB Medium',
          temperature: 37,
          pH: 7.2,
          dissolvedOxygen: 40,
        },
        measurements: [],
        createdAt: '2023-01-01T00:00:00Z',
        updatedAt: '2023-01-01T00:00:00Z',
      };
      expect(() => BioprocessBatchSchema.parse(validBatch)).not.toThrow();
    });

    it('should allow optional fields', () => {
      const minimalBatch = {
        id: 'BATCH-2023-001',
        name: 'Test Batch',
        bioreactorType: 'stirred-tank',
        phase: 'production',
        startDate: '2023-01-01T00:00:00Z',
        metadata: {
          organism: 'E. coli',
          productName: 'Insulin',
          targetProduct: 'Human Insulin',
          mediaType: 'LB Medium',
          temperature: 37,
          pH: 7.2,
          dissolvedOxygen: 40,
        },
        measurements: [],
        createdAt: '2023-01-01T00:00:00Z',
        updatedAt: '2023-01-01T00:00:00Z',
      };
      expect(() => BioprocessBatchSchema.parse(minimalBatch)).not.toThrow();
    });

    it('should validate batch with endDate', () => {
      const completedBatch = {
        id: 'BATCH-2023-001',
        name: 'Test Batch',
        bioreactorType: 'stirred-tank',
        phase: 'complete',
        startDate: '2023-01-01T00:00:00Z',
        endDate: '2023-01-05T00:00:00Z',
        metadata: {
          organism: 'E. coli',
          productName: 'Insulin',
          targetProduct: 'Human Insulin',
          mediaType: 'LB Medium',
          temperature: 37,
          pH: 7.2,
          dissolvedOxygen: 40,
        },
        measurements: [],
        createdAt: '2023-01-01T00:00:00Z',
        updatedAt: '2023-01-05T00:00:00Z',
      };
      expect(() => BioprocessBatchSchema.parse(completedBatch)).not.toThrow();
    });
  });

  describe('BioprocessRowSchema', () => {
    it('should validate a complete row', () => {
      const validRow = {
        id: 'BATCH-2023-001',
        name: 'Test Batch',
        phase: 'production',
        startDate: '2023-01-01T00:00:00Z',
        duration: '4 days',
        yield: 85.5,
        temperature: 37,
        pH: 7.2,
        dissolvedOxygen: 40,
        viability: 95,
        status: 'active',
      };
      expect(() => BioprocessRowSchema.parse(validRow)).not.toThrow();
    });

    it('should validate all status values', () => {
      const statuses = ['active', 'complete', 'failed'];
      statuses.forEach((status) => {
        const row = {
          id: 'BATCH-2023-001',
          name: 'Test Batch',
          phase: 'production',
          startDate: '2023-01-01T00:00:00Z',
          duration: '4 days',
          yield: 85.5,
          temperature: 37,
          pH: 7.2,
          dissolvedOxygen: 40,
          viability: 95,
          status,
        };
        expect(() => BioprocessRowSchema.parse(row)).not.toThrow();
      });
    });

    it('should reject invalid status values', () => {
      const invalidRow = {
        id: 'BATCH-2023-001',
        name: 'Test Batch',
        phase: 'production',
        startDate: '2023-01-01T00:00:00Z',
        duration: '4 days',
        yield: 85.5,
        temperature: 37,
        pH: 7.2,
        dissolvedOxygen: 40,
        viability: 95,
        status: 'in-progress', // Invalid status
      };
      expect(() => BioprocessRowSchema.parse(invalidRow)).toThrow();
    });
  });
});
