import { describe, expect, it } from 'vitest';
import {
  BioprocessBatchSchema,
  BioprocessMetadataSchema,
  BioprocessRowSchema,
  BioreactorTypeSchema,
  ProcessPhaseSchema,
} from '../bioprocess.schema';
import { validBioprocessBatch, validBioprocessRow, validMetadata } from './fixtures';

describe('Bioprocess Schemas', () => {
  describe('BioreactorTypeSchema', () => {
    it('should validate all bioreactor types', () => {
      const types = ['stirred-tank', 'airlift', 'bubble-column', 'membrane'];
      types.forEach((type) => {
        expect(() => BioreactorTypeSchema.parse(type)).not.toThrow();
      });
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
      expect(() => BioprocessMetadataSchema.parse(validMetadata)).not.toThrow();
    });

    it('should reject invalid temperature values', () => {
      expect(() =>
        BioprocessMetadataSchema.parse({ ...validMetadata, temperature: 101 })
      ).toThrow();
    });

    it('should reject invalid pH values', () => {
      expect(() => BioprocessMetadataSchema.parse({ ...validMetadata, pH: 15 })).toThrow();
    });

    it('should reject invalid dissolved oxygen values', () => {
      expect(() =>
        BioprocessMetadataSchema.parse({ ...validMetadata, dissolvedOxygen: 101 })
      ).toThrow();
    });
  });

  describe('BioprocessBatchSchema', () => {
    it('should validate a complete batch', () => {
      expect(() => BioprocessBatchSchema.parse(validBioprocessBatch)).not.toThrow();
    });

    it('should allow optional fields', () => {
      expect(() => BioprocessBatchSchema.parse(validBioprocessBatch)).not.toThrow();
    });

    it('should validate batch with endDate', () => {
      const completedBatch = {
        ...validBioprocessBatch,
        phase: 'complete',
        endDate: '2023-01-05T00:00:00Z',
        updatedAt: '2023-01-05T00:00:00Z',
      };
      expect(() => BioprocessBatchSchema.parse(completedBatch)).not.toThrow();
    });
  });

  describe('BioprocessRowSchema', () => {
    it('should validate a complete row', () => {
      expect(() => BioprocessRowSchema.parse(validBioprocessRow)).not.toThrow();
    });

    it('should validate all status values', () => {
      const statuses = ['active', 'complete', 'failed'] as const;
      statuses.forEach((status) => {
        expect(() => BioprocessRowSchema.parse({ ...validBioprocessRow, status })).not.toThrow();
      });
    });

    it('should reject invalid status values', () => {
      expect(() =>
        BioprocessRowSchema.parse({ ...validBioprocessRow, status: 'in-progress' })
      ).toThrow();
    });
  });
});
