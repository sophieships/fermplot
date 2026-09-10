import { describe, expect, it } from 'vitest';
import { DataRevisionSchema, QualitySchema } from '../common.schema';

describe('Common Schemas', () => {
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

  describe('DataRevisionSchema', () => {
    it('accepts canonical PostgreSQL BIGINT revisions', () => {
      expect(DataRevisionSchema.parse('0')).toBe('0');
      expect(DataRevisionSchema.parse('9223372036854775807')).toBe('9223372036854775807');
    });

    it.each([
      '01',
      '-1',
      '9223372036854775808',
      1,
    ])('rejects non-canonical revision %s', (value) => {
      expect(() => DataRevisionSchema.parse(value)).toThrow();
    });
  });
});
