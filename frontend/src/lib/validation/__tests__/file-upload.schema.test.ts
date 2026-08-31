import { describe, expect, it } from 'vitest';
import { FileUploadResponseSchema, ResolutionStatusSchema } from '../file-upload.schema';
import { VALID_UUID } from './fixtures';

describe('File Upload Schemas', () => {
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
      data_source_id: VALID_UUID,
      run_id: VALID_UUID,
      data_revision: '0',
      filename: 'test.csv',
      status: 'completed',
      rows_processed: 100,
      columns_detected: ['Time (h)', 'OD 600'],
      time_ranges: {},
      interpretation: {
        kind: 'timeseries',
        timezone: 'UTC',
        timestamp_policy: 'strict_iso8601_v1',
        parser_version: 'fermplot_csv_v2',
        fingerprint: 'a'.repeat(64),
      },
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

    it('should accept the duplicate short-circuit payload the backend returns', () => {
      // backend/app/api/endpoints/upload.py builds this shape when the pre-insert duplicate
      // lookup finds an existing data source for this run + checksum and that data source
      // has no uploaded file behind it.
      const duplicateResponse = {
        ...baseResponse,
        file_id: null,
        job_id: null,
        is_duplicate: true,
        time_ranges: { 'OD 600': [0, 24] },
      };
      const parsed = FileUploadResponseSchema.parse(duplicateResponse);
      expect(parsed.file_id).toBeNull();
      expect(parsed.run_id).toBe(VALID_UUID);
      expect(parsed.is_duplicate).toBe(true);
    });

    it('should accept a time_ranges entry that is not a pair', () => {
      // The backend declares `dict[str, list[float]]`; the two-element pair every writer
      // happens to emit is not part of the contract.
      expect(() =>
        FileUploadResponseSchema.parse({ ...baseResponse, time_ranges: { 'OD 600': [0] } })
      ).not.toThrow();
    });

    it('should accept the null resolution_status the backend model can emit', () => {
      // `Optional[ResolutionStatus] = None` serializes as null, not as an absent key.
      expect(() =>
        FileUploadResponseSchema.parse({ ...baseResponse, resolution_status: null })
      ).not.toThrow();
    });

    // Tolerated for forward-compatibility: consumers read a definite boolean, never
    // `undefined`, even if a backend ever stops sending the field.
    it('should default is_duplicate to false when the field is absent', () => {
      expect(FileUploadResponseSchema.parse(baseResponse).is_duplicate).toBe(false);
    });

    it('should reject a response missing data_source_id', () => {
      const withoutDataSource = Object.fromEntries(
        Object.entries(baseResponse).filter(([key]) => key !== 'data_source_id')
      );
      expect(() => FileUploadResponseSchema.parse(withoutDataSource)).toThrow();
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
