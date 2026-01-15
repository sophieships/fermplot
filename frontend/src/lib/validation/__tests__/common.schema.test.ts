import { describe, expect, it } from 'vitest';
import { BatchIdSchema, DateRangeSchema, PaginationSchema, QualitySchema } from '../common.schema';

describe('Common Schemas', () => {
  describe('DateRangeSchema', () => {
    it('should validate valid date ranges', () => {
      const validRange = {
        start: '2023-01-01T00:00:00Z',
        end: '2023-12-31T23:59:59Z',
      };
      expect(() => DateRangeSchema.parse(validRange)).not.toThrow();
    });

    it('should reject invalid date formats', () => {
      const invalidRange = {
        start: '2023-01-01',
        end: '2023-12-31',
      };
      expect(() => DateRangeSchema.parse(invalidRange)).toThrow();
    });

    it('should reject missing fields', () => {
      const incompleteRange = { start: '2023-01-01T00:00:00Z' };
      expect(() => DateRangeSchema.parse(incompleteRange)).toThrow();
    });

    it('should reject end date before start date', () => {
      const invalidRange = {
        start: '2023-12-31T23:59:59Z',
        end: '2023-01-01T00:00:00Z',
      };
      expect(() => DateRangeSchema.parse(invalidRange)).toThrow();
    });

    it('should accept same start and end date', () => {
      const sameDate = {
        start: '2023-06-15T12:00:00Z',
        end: '2023-06-15T12:00:00Z',
      };
      expect(() => DateRangeSchema.parse(sameDate)).not.toThrow();
    });
  });

  describe('PaginationSchema', () => {
    it('should validate valid pagination', () => {
      const validPagination = {
        page: 1,
        pageSize: 20,
        total: 100,
      };
      expect(() => PaginationSchema.parse(validPagination)).not.toThrow();
    });

    it('should reject negative page numbers', () => {
      const invalidPagination = {
        page: -1,
        pageSize: 20,
        total: 100,
      };
      expect(() => PaginationSchema.parse(invalidPagination)).toThrow();
    });

    it('should reject pageSize over 100', () => {
      const invalidPagination = {
        page: 1,
        pageSize: 101,
        total: 100,
      };
      expect(() => PaginationSchema.parse(invalidPagination)).toThrow();
    });

    it('should reject non-integer values', () => {
      const invalidPagination = {
        page: 1.5,
        pageSize: 20,
        total: 100,
      };
      expect(() => PaginationSchema.parse(invalidPagination)).toThrow();
    });
  });

  describe('QualitySchema', () => {
    it('should validate all quality values', () => {
      expect(() => QualitySchema.parse('good')).not.toThrow();
      expect(() => QualitySchema.parse('suspect')).not.toThrow();
      expect(() => QualitySchema.parse('bad')).not.toThrow();
    });

    it('should reject invalid quality values', () => {
      expect(() => QualitySchema.parse('excellent')).toThrow();
      expect(() => QualitySchema.parse('poor')).toThrow();
      expect(() => QualitySchema.parse('')).toThrow();
    });
  });

  describe('BatchIdSchema', () => {
    it('should validate correct batch ID format', () => {
      expect(() => BatchIdSchema.parse('BATCH-2023-001')).not.toThrow();
      expect(() => BatchIdSchema.parse('BATCH-2024-999')).not.toThrow();
    });

    it('should reject invalid batch ID formats', () => {
      expect(() => BatchIdSchema.parse('BATCH-23-001')).toThrow();
      expect(() => BatchIdSchema.parse('BATCH-2023-1')).toThrow();
      expect(() => BatchIdSchema.parse('BATCH-2023-0001')).toThrow();
      expect(() => BatchIdSchema.parse('B-2023-001')).toThrow();
      expect(() => BatchIdSchema.parse('BATCH-2023-ABC')).toThrow();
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
