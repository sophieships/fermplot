import { describe, expect, it } from 'vitest';
import { QualitySchema } from '../common.schema';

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
});
