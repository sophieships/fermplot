import { describe, it, expect, vi } from 'vitest';
import { z } from 'zod';
import { safeParse, parseWithDefault, validateResponse } from '../utils';

describe('Validation Utils', () => {
  describe('safeParse', () => {
    const TestSchema = z.object({
      name: z.string(),
      age: z.number(),
    });

    it('should return parsed data for valid input', () => {
      const validData = { name: 'John', age: 30 };
      const result = safeParse(TestSchema, validData);
      expect(result).toEqual(validData);
    });

    it('should return null for invalid input', () => {
      const invalidData = { name: 'John', age: 'thirty' };
      const result = safeParse(TestSchema, invalidData);
      expect(result).toBeNull();
    });

    it('should log error with context when provided', () => {
      const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      const invalidData = { name: 'John' };
      
      safeParse(TestSchema, invalidData, 'test context');
      
      expect(consoleSpy).toHaveBeenCalledWith(
        'Validation error in test context:',
        expect.any(Object)
      );
      
      consoleSpy.mockRestore();
    });

    it('should handle non-Zod errors', () => {
      const BrokenSchema = z.custom(() => {
        throw new Error('Not a Zod error');
      });
      
      const result = safeParse(BrokenSchema, 'any data');
      expect(result).toBeNull();
    });
  });

  describe('parseWithDefault', () => {
    const TestSchema = z.object({
      name: z.string(),
      count: z.number(),
    });

    const defaultValue = { name: 'Default', count: 0 };

    it('should return parsed data for valid input', () => {
      const validData = { name: 'Test', count: 5 };
      const result = parseWithDefault(TestSchema, validData, defaultValue);
      expect(result).toEqual(validData);
    });

    it('should return default value for invalid input', () => {
      const invalidData = { name: 'Test', count: 'five' };
      const result = parseWithDefault(TestSchema, invalidData, defaultValue);
      expect(result).toEqual(defaultValue);
    });

    it('should return default value for null/undefined input', () => {
      expect(parseWithDefault(TestSchema, null, defaultValue)).toEqual(defaultValue);
      expect(parseWithDefault(TestSchema, undefined, defaultValue)).toEqual(defaultValue);
    });
  });

  describe('validateResponse', () => {
    const TestSchema = z.object({
      success: z.boolean(),
      data: z.string(),
    });

    it('should parse successful response', async () => {
      const mockResponse = new Response(
        JSON.stringify({ success: true, data: 'test' }),
        { status: 200, statusText: 'OK' }
      );

      const result = await validateResponse(mockResponse, TestSchema);
      expect(result).toEqual({ success: true, data: 'test' });
    });

    it('should throw error for non-ok response', async () => {
      const mockResponse = new Response(
        JSON.stringify({ error: 'Not found' }),
        { status: 404, statusText: 'Not Found' }
      );

      await expect(validateResponse(mockResponse, TestSchema))
        .rejects.toThrow('API Error: 404 Not Found');
    });

    it('should throw validation error for invalid response data', async () => {
      const mockResponse = new Response(
        JSON.stringify({ success: 'yes', data: 123 }), // Invalid types
        { status: 200, statusText: 'OK' }
      );

      await expect(validateResponse(mockResponse, TestSchema))
        .rejects.toThrow();
    });

    it('should handle malformed JSON', async () => {
      const mockResponse = new Response(
        'not json',
        { status: 200, statusText: 'OK' }
      );

      await expect(validateResponse(mockResponse, TestSchema))
        .rejects.toThrow();
    });
  });
});