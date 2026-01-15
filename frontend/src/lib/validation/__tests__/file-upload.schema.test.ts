import { describe, expect, it } from 'vitest';
import {
  FileUploadResponseSchema,
  FileUploadSchema,
  ResolutionStatusSchema,
} from '../file-upload.schema';

describe('File Upload Schemas', () => {
  describe('FileUploadSchema', () => {
    it('should validate valid file upload', () => {
      const validFile = {
        name: 'test.csv',
        size: 1024,
        type: 'text/csv',
        lastModified: Date.now(),
      };
      expect(() => FileUploadSchema.parse(validFile)).not.toThrow();
    });
  });

  describe('ResolutionStatusSchema', () => {
    it('should validate complete resolution status', () => {
      const validStatus = {
        resolved: ['od_600', 'temperature'],
        auto_created: ['custom_metric'],
        ambiguous: {
          pH: {
            selected: 'ph_value',
            candidates: ['ph_value', 'ph_reading'],
          },
        },
        fallback: ['unknown_column'],
      };
      expect(() => ResolutionStatusSchema.parse(validStatus)).not.toThrow();
    });

    it('should validate empty resolution status', () => {
      const emptyStatus = {
        resolved: [],
        auto_created: [],
        ambiguous: {},
        fallback: [],
      };
      expect(() => ResolutionStatusSchema.parse(emptyStatus)).not.toThrow();
    });
  });

  describe('FileUploadResponseSchema', () => {
    it('should validate complete upload response', () => {
      const validResponse = {
        file_id: '123e4567-e89b-12d3-a456-426614174000',
        filename: 'test.csv',
        status: 'completed',
        rows_processed: 100,
        columns_detected: ['Time (h)', 'OD 600'],
        time_ranges: { 'OD 600': [0, 24] },
      };
      expect(() => FileUploadResponseSchema.parse(validResponse)).not.toThrow();
    });

    it('should validate response with resolution status', () => {
      const responseWithResolution = {
        file_id: '123e4567-e89b-12d3-a456-426614174000',
        filename: 'test.csv',
        status: 'completed',
        rows_processed: 100,
        columns_detected: ['Time (h)', 'OD 600'],
        time_ranges: {},
        resolution_status: {
          resolved: ['od_600'],
          auto_created: [],
          ambiguous: {},
          fallback: [],
        },
      };
      expect(() => FileUploadResponseSchema.parse(responseWithResolution)).not.toThrow();
    });

    it('should validate response with warnings', () => {
      const responseWithWarnings = {
        file_id: 'abc123',
        filename: 'data.csv',
        status: 'completed',
        rows_processed: 50,
        columns_detected: ['Time (h)'],
        time_ranges: {},
        warnings: ['Some columns were skipped'],
        skipped_measurements: ['Unknown Column'],
      };
      expect(() => FileUploadResponseSchema.parse(responseWithWarnings)).not.toThrow();
    });

    it('should reject negative rows_processed', () => {
      const invalidResponse = {
        file_id: 'abc',
        filename: 'test.csv',
        status: 'completed',
        rows_processed: -5,
        columns_detected: [],
        time_ranges: {},
      };
      expect(() => FileUploadResponseSchema.parse(invalidResponse)).toThrow();
    });
  });
});
