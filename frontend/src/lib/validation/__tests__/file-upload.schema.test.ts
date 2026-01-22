import { describe, expect, it } from 'vitest';
import {
  FileUploadResponseSchema,
  FileUploadSchema,
  ResolutionStatusSchema,
} from '../file-upload.schema';
import { VALID_UUID } from './fixtures';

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
          pH: { selected: 'ph_value', candidates: ['ph_value', 'ph_reading'] },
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
    const baseResponse = {
      file_id: VALID_UUID,
      run_id: VALID_UUID,
      filename: 'test.csv',
      status: 'completed',
      rows_processed: 100,
      columns_detected: ['Time (h)', 'OD 600'],
      time_ranges: {},
    };

    it('should validate complete upload response', () => {
      expect(() =>
        FileUploadResponseSchema.parse({ ...baseResponse, time_ranges: { 'OD 600': [0, 24] } })
      ).not.toThrow();
    });

    it('should validate response with resolution status', () => {
      const responseWithResolution = {
        ...baseResponse,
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
        ...baseResponse,
        file_id: 'abc123',
        run_id: 'def456',
        filename: 'data.csv',
        rows_processed: 50,
        columns_detected: ['Time (h)'],
        warnings: ['Some columns were skipped'],
        skipped_measurements: ['Unknown Column'],
      };
      expect(() => FileUploadResponseSchema.parse(responseWithWarnings)).not.toThrow();
    });

    it('should reject negative rows_processed', () => {
      const invalidResponse = {
        ...baseResponse,
        file_id: 'abc',
        run_id: 'def',
        rows_processed: -5,
      };
      expect(() => FileUploadResponseSchema.parse(invalidResponse)).toThrow();
    });
  });
});
