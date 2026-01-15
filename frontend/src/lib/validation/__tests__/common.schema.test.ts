import { describe, expect, it } from 'vitest';
import { BatchIdSchema, DateRangeSchema, PaginationSchema, QualitySchema } from '../common.schema';
import { VALID_BATCH_ID, VALID_DATETIME, VALID_DATETIME_END } from './fixtures';

describe('Common Schemas', () => {
  describe('DateRangeSchema', () => {
    it('should validate valid date ranges', () => {
      const validRange = { start: VALID_DATETIME, end: VALID_DATETIME_END };
      expect(() => DateRangeSchema.parse(validRange)).not.toThrow();
    });

    it('should reject invalid date formats', () => {
      const invalidRange = { start: '2023-01-01', end: '2023-12-31' };
      expect(() => DateRangeSchema.parse(invalidRange)).toThrow();
    });

    it('should reject missing fields', () => {
      const incompleteRange = { start: VALID_DATETIME };
      expect(() => DateRangeSchema.parse(incompleteRange)).toThrow();
    });

    it('should reject end date before start date', () => {
      const invalidRange = { start: VALID_DATETIME_END, end: VALID_DATETIME };
      expect(() => DateRangeSchema.parse(invalidRange)).toThrow();
    });

    it('should accept same start and end date', () => {
      const sameDate = { start: VALID_DATETIME, end: VALID_DATETIME };
      expect(() => DateRangeSchema.parse(sameDate)).not.toThrow();
    });
  });

  describe('PaginationSchema', () => {
    it('should validate valid pagination', () => {
      expect(() => PaginationSchema.parse({ page: 1, pageSize: 20, total: 100 })).not.toThrow();
    });

    it('should reject negative page numbers', () => {
      expect(() => PaginationSchema.parse({ page: -1, pageSize: 20, total: 100 })).toThrow();
    });

    it('should reject pageSize over 100', () => {
      expect(() => PaginationSchema.parse({ page: 1, pageSize: 101, total: 100 })).toThrow();
    });

    it('should reject non-integer values', () => {
      expect(() => PaginationSchema.parse({ page: 1.5, pageSize: 20, total: 100 })).toThrow();
    });
  });

  describe('QualitySchema', () => {
    it('should validate all quality values', () => {
      ['good', 'suspect', 'bad'].forEach((quality) => {
        expect(() => QualitySchema.parse(quality)).not.toThrow();
      });
    });

    it('should reject invalid quality values', () => {
      ['excellent', 'poor', ''].forEach((quality) => {
        expect(() => QualitySchema.parse(quality)).toThrow();
      });
    });
  });

  describe('BatchIdSchema', () => {
    it('should validate correct batch ID format', () => {
      expect(() => BatchIdSchema.parse(VALID_BATCH_ID)).not.toThrow();
      expect(() => BatchIdSchema.parse('BATCH-2024-999')).not.toThrow();
    });

    it('should reject invalid batch ID formats', () => {
      const invalidIds = [
        'BATCH-23-001',
        'BATCH-2023-1',
        'BATCH-2023-0001',
        'B-2023-001',
        'BATCH-2023-ABC',
      ];
      invalidIds.forEach((id) => {
        expect(() => BatchIdSchema.parse(id)).toThrow();
      });
    });

    it('should provide helpful error message', () => {
      try {
        BatchIdSchema.parse('invalid-id');
      } catch (error) {
        expect((error as { errors: Array<{ message: string }> }).errors[0].message).toContain(
          'Invalid batch ID format'
        );
      }
    });
  });
});
